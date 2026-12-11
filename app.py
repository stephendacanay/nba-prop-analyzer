upgraded_code = '''import math
import requests
import pandas as pd
import streamlit as st

# ---------------------------------------------------------
# PAGE CONFIG & SESSION STATE INIT
# ---------------------------------------------------------
st.set_page_config(
    page_title="NBA Pre-Game Prop, Ladder & Parlay Analyzer",
    page_icon="🏀",
    layout="wide",
)

if "parlay_legs" not in st.session_state:
    st.session_state.parlay_legs = []

ESPN_BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_WEB_BASE = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json",
}

PROP_STAT_MAP = {
    "Points (PTS)": "PTS",
    "Rebounds (REB)": "REB",
    "Assists (AST)": "AST",
    "Pts + Reb + Ast (PRA)": "PRA",
    "Pts + Reb (PR)": "PR",
    "Pts + Ast (PA)": "PA",
    "Reb + Ast (RA)": "RA",
    "3-Pointers Made (FG3M)": "FG3M",
}

LADDER_STEP_MAP = {
    "PTS": 2.0,
    "REB": 1.0,
    "AST": 1.0,
    "PRA": 3.0,
    "PR": 2.0,
    "PA": 2.0,
    "RA": 2.0,
    "FG3M": 1.0,
}

POS_ALLOWED_COL_MAP = {
    "PTS": ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS_ALWD_TOUGH_RK"),
    "REB": ("REB_ALWD", "REB_ALWD_SOFT_RK", "REB_ALWD_TOUGH_RK"),
    "AST": ("AST_ALWD", "AST_ALWD_SOFT_RK", "AST_ALWD_TOUGH_RK"),
    "FG3M": ("3PM_ALWD", "3PM_ALWD_SOFT_RK", "3PM_ALWD_TOUGH_RK"),
    "PRA": ("PRA_ALWD", "PRA_ALWD_SOFT_RK", "PRA_ALWD_TOUGH_RK"),
    "PR": ("PR_ALWD", "PR_ALWD_SOFT_RK", "PR_ALWD_TOUGH_RK"),
    "PA": ("PA_ALWD", "PA_ALWD_SOFT_RK", "PA_ALWD_TOUGH_RK"),
    "RA": ("RA_ALWD", "RA_ALWD_SOFT_RK", "RA_ALWD_TOUGH_RK"),
}


def pos_bucket(pos_str: str) -> str:
    p = str(pos_str).upper()
    if "C" in p and "G" not in p:
        return "C"
    if "F" in p:
        return "F"
    return "G"


def smart_player_line(logs: pd.DataFrame, stat_col: str) -> float:
    """Computes a realistic sportsbook-style .5 line around each player's season average."""
    if logs.empty or stat_col not in logs.columns:
        return 0.5
    avg_val = float(logs[stat_col].mean())
    base_half = math.floor(avg_val) + 0.5
    return max(0.5, base_half)


def infer_player_archetype(player_row: pd.Series, logs: pd.DataFrame) -> str:
    """Automatically classifies player style from real box-score & shooting stats."""
    pg = pos_bucket(player_row.get("POSITION", "F"))
    if logs.empty:
        return (
            "Physical / Paint Forward"
            if pg == "F"
            else ("Interior Big / Rim Runner" if pg == "C" else "Perimeter / 3-Level Scorer")
        )

    avg_ast = float(logs["AST"].mean()) if "AST" in logs.columns else 0.0
    avg_reb = float(logs["REB"].mean()) if "REB" in logs.columns else 0.0
    avg_3pm = float(logs["FG3M"].mean()) if "FG3M" in logs.columns else 0.0
    avg_pts = float(logs["PTS"].mean()) if "PTS" in logs.columns else 0.0
    fg3_share = (avg_3pm * 3.0 / max(1.0, avg_pts)) if avg_pts > 0 else 0.0

    if avg_ast >= 5.5:
        return "High-Usage Playmaker / Hub"
    if pg == "C":
        return "Interior Big / Rim Runner"
    if pg == "F":
        if avg_reb >= 7.0 and avg_pts >= 14.0:
            return "Physical / Paint Forward"
        if avg_3pm >= 2.2 or fg3_share >= 0.42:
            return "Stretch / Catch-and-Shoot Wing"
        return "Transition / Slasher"
    if avg_3pm >= 2.8 or fg3_share >= 0.45:
        return "Stretch / Catch-and-Shoot Wing"
    return "Perimeter / 3-Level Scorer"


def infer_team_tendencies_and_weaknesses(
    team_row: pd.Series, pos_matrix_df: pd.DataFrame
) -> tuple[list[str], list[str], list[dict]]:
    """
    Automatically derives opponent defensive/game tendencies AND explicit exploitable weaknesses
    purely from ESPN standings & positional stats allowed (PTS, REB, AST, 3PM, PRA).
    Note: SOFT_RK = #1 is softest (most allowed), #30 is toughest (fewest allowed).
    Returns (auto_tags, stat_evidence_notes, weakness_cards).
    """
    tags = []
    evidence = []
    weaknesses = []

    opp_ppg = float(team_row.get("OPP_PTS", 112.0))
    team_ppg = float(team_row.get("PTS", 112.0))
    def_soft_rk = int(team_row.get("DEF_SOFTNESS_RK", 15))
    pace_soft_rk = int(team_row.get("PACE_SOFTNESS_RK", 15))
    abbr = str(team_row.get("TEAM_ABBR", "OPP")).upper()

    if pace_soft_rk <= 10 or (team_ppg + opp_ppg) >= 230.0:
        tags.append("High-Pace Shootout / Fast Tempo")
        evidence.append(f"High combined scoring ({team_ppg + opp_ppg:.1f} total PPG, #{pace_soft_rk} fastest pace)")
        weaknesses.append({
            "Weakness": "Fast Tempo / High Possession Volume",
            "Target Market": "All Overs (PTS, PRA, AST)",
            "Stat Proof": f"{team_ppg + opp_ppg:.1f} combined PPG (#{pace_soft_rk} fastest pace)",
            "Severity": "High" if pace_soft_rk <= 6 else "Moderate",
        })
    elif pace_soft_rk >= 22 or (team_ppg + opp_ppg) <= 216.0:
        evidence.append(f"Controlled / slower scoring environment ({team_ppg + opp_ppg:.1f} total PPG, #{pace_soft_rk} pace)")

    if def_soft_rk <= 10 or opp_ppg >= 115.5:
        tags.append("Gives up Transition / Fastbreak")
        evidence.append(f"Leaks {opp_ppg:.1f} OPP PPG (#{def_soft_rk} softest overall defense)")
        weaknesses.append({
            "Weakness": "Leaky Overall Scoring Defense",
            "Target Market": "Primary Scorers (PTS / PRA)",
            "Stat Proof": f"{opp_ppg:.1f} OPP PPG (#{def_soft_rk} softest in NBA)",
            "Severity": "High" if def_soft_rk <= 5 else "Moderate",
        })

    if not pos_matrix_df.empty:
        sub = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == abbr]
        pos_names = {"G": "Guards", "F": "Forwards", "C": "Centers"}
        stat_checks = [
            ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS", "Points"),
            ("REB_ALWD", "REB_ALWD_SOFT_RK", "REB", "Rebounds"),
            ("AST_ALWD", "AST_ALWD_SOFT_RK", "AST", "Assists"),
            ("3PM_ALWD", "3PM_ALWD_SOFT_RK", "FG3M", "3-Pointers"),
            ("PRA_ALWD", "PRA_ALWD_SOFT_RK", "PRA", "PRA"),
        ]

        for _, r in sub.iterrows():
            pg = r["POS_GROUP"]
            p_label = pos_names.get(pg, pg)
            for val_col, rk_col, m_code, m_name in stat_checks:
                rk = int(r[rk_col])
                val = float(r[val_col])
                if rk <= 10:
                    weaknesses.append({
                        "Weakness": f"Soft vs {p_label} ({m_name})",
                        "Target Market": f"{p_label} {m_code} Overs",
                        "Stat Proof": f"Allows {val:.1f} {m_code}/G to {p_label} (#{rk} softest)",
                        "Severity": "High" if rk <= 5 else "Moderate",
                    })

        f_row = sub[sub["POS_GROUP"] == "F"]
        c_row = sub[sub["POS_GROUP"] == "C"]
        g_row = sub[sub["POS_GROUP"] == "G"]

        if not f_row.empty and int(f_row.iloc[0]["PTS_ALWD_SOFT_RK"]) <= 10:
            fr = f_row.iloc[0]
            tags.append("Gives up Physical / Paint Forwards")
            evidence.append(f"Allows {fr['PTS_ALWD']:.1f} PTS/G to Forwards (#{int(fr['PTS_ALWD_SOFT_RK'])} softest)")

        if not c_row.empty and int(c_row.iloc[0]["REB_ALWD_SOFT_RK"]) <= 10:
            cr = c_row.iloc[0]
            tags.append("Vulnerable on Offensive Glass / Second Chance")
            evidence.append(f"Allows {cr['REB_ALWD']:.1f} REB/G to Centers (#{int(cr['REB_ALWD_SOFT_RK'])} softest)")

        if not g_row.empty:
            gr = g_row.iloc[0]
            if int(gr["3PM_ALWD_SOFT_RK"]) <= 10:
                tags.append("Over-helps / Opens Kickout 3s")
                evidence.append(f"Allows {gr['3PM_ALWD']:.1f} 3PM/G to Guards (#{int(gr['3PM_ALWD_SOFT_RK'])} softest)")
            elif int(gr["PTS_ALWD_SOFT_RK"]) <= 10:
                tags.append("Drops / Soft vs Pull-Up & Midrange")
                evidence.append(f"Allows {gr['PTS_ALWD']:.1f} PTS/G to Guards (#{int(gr['PTS_ALWD_SOFT_RK'])} softest)")

    dedup_tags = list(dict.fromkeys(tags))
    return dedup_tags, evidence, weaknesses


def compute_automated_scheme_fit(
    archetype: str,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
) -> tuple[float, list[str], list[str]]:
    """
    Automatically computes style/tendency adjustment from ESPN team & positional stats.
    Note: DEF_TOUGHNESS_RK = #1 is toughest (fewest OPP PPG), #30 is softest.
    """
    detected_tags, _, _ = infer_team_tendencies_and_weaknesses(def_team_row, pos_matrix_df)
    adj = 0.0
    reasons = []
    tags_set = set(detected_tags)

    fit_rules = {
        "Physical / Paint Forward": {
            "Gives up Physical / Paint Forwards": (0.05, "ESPN stats: OPP allows high PTS to Forwards"),
            "Vulnerable on Offensive Glass / Second Chance": (0.02, "ESPN stats: OPP soft on big/glass production"),
            "Over-helps / Opens Kickout 3s": (0.015, "ESPN stats: OPP leaks perimeter 3PM"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "Transition / Slasher": {
            "Gives up Transition / Fastbreak": (0.055, "ESPN stats: OPP surrenders high PPG (#softest defense)"),
            "High-Pace Shootout / Fast Tempo": (0.025, "ESPN stats: fast scoring tempo"),
        },
        "Perimeter / 3-Level Scorer": {
            "Drops / Soft vs Pull-Up & Midrange": (0.05, "ESPN stats: OPP allows elevated Guard scoring"),
            "Gives up Transition / Fastbreak": (0.025, "ESPN stats: soft overall PPG allowed"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "High-Usage Playmaker / Hub": {
            "Over-helps / Opens Kickout 3s": (0.045, "ESPN stats: OPP leaks 3PM (kickout/drive-and-kick profile)"),
            "Gives up Transition / Fastbreak": (0.025, "ESPN stats: soft overall scoring defense"),
            "High-Pace Shootout / Fast Tempo": (0.025, "ESPN stats: high-scoring tempo"),
        },
        "Stretch / Catch-and-Shoot Wing": {
            "Over-helps / Opens Kickout 3s": (0.06, "ESPN stats: OPP surrenders high 3PM volume"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "Interior Big / Rim Runner": {
            "Vulnerable on Offensive Glass / Second Chance": (0.055, "ESPN stats: OPP allows high Center REB"),
            "Gives up Physical / Paint Forwards": (0.03, "ESPN stats: OPP allows high Forward scoring"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
    }

    rules_for_arch = fit_rules.get(archetype, {})
    for tag in tags_set:
        if tag in rules_for_arch:
            delta, msg = rules_for_arch[tag]
            adj += delta
            reasons.append(msg)

    def_tough_rk = int(def_team_row.get("DEF_TOUGHNESS_RK", 15))
    if def_tough_rk <= 7 and not reasons:
        adj -= 0.03
        reasons.append(f"ESPN stats: stingy overall defense (#{def_tough_rk} fewest OPP PPG allowed)")

    adj = max(-0.07, min(0.09, adj))
    return round(adj, 4), reasons, detected_tags


@st.cache_data(ttl=900)
def fetch_espn_teams_and_standings() -> pd.DataFrame:
    """Fetches all 30 NBA teams with real 2026-27 PPG, OPP PPG, and records."""
    teams_resp = requests.get(f"{ESPN_BASE}/teams?limit=40", headers=HEADERS, timeout=20).json()
    raw_teams = teams_resp["sports"][0]["leagues"][0]["teams"]

    standings_resp = requests.get(
        "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings",
        headers=HEADERS,
        timeout=20,
    ).json()

    stats_by_id = {}
    for group in standings_resp.get("children", []):
        for entry in group.get("standings", {}).get("entries", []):
            tid = str(entry["team"]["id"])
            stat_dict = {s["name"]: s.get("value", 0.0) for s in entry.get("stats", [])}
            stats_by_id[tid] = stat_dict

    rows = []
    for item in raw_teams:
        t = item["team"]
        tid = str(t["id"])
        st_data = stats_by_id.get(tid, {})
        wins = int(st_data.get("wins", 0))
        losses = int(st_data.get("losses", 0))
        gp = max(1, wins + losses)
        ppg = round(float(st_data.get("avgPointsFor", 112.0)), 1)
        opp_ppg = round(float(st_data.get("avgPointsAgainst", 112.0)), 1)

        rows.append({
            "TEAM_ID": tid,
            "TEAM_NAME": t["displayName"],
            "TEAM_ABBR": t["abbreviation"],
            "GP": gp,
            "W": wins,
            "L": losses,
            "PTS": ppg,
            "OPP_PTS": opp_ppg,
            "NET_DIFF": round(ppg - opp_ppg, 1),
        })

    df = pd.DataFrame(rows).sort_values("TEAM_NAME").reset_index(drop=True)
    # DEF_TOUGHNESS_RK: #1 = fewest OPP PPG allowed (toughest), #30 = most OPP PPG allowed (softest)
    df["DEF_TOUGHNESS_RK"] = df["OPP_PTS"].rank(ascending=True, method="min").astype(int)
    # DEF_SOFTNESS_RK: #1 = most OPP PPG allowed (softest), #30 = fewest OPP PPG allowed (toughest)
    df["DEF_SOFTNESS_RK"] = df["OPP_PTS"].rank(ascending=False, method="min").astype(int)
    df["OFF_RANK_HIGH_TO_LOW"] = df["PTS"].rank(ascending=False, method="min").astype(int)
    df["PACE_SOFTNESS_RK"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=False, method="min").astype(int)
    return df


@st.cache_data(ttl=900)
def fetch_team_roster(team_id: str) -> pd.DataFrame:
    """Fetches current active roster and injury flags for a team."""
    url = f"{ESPN_BASE}/teams/{team_id}/roster"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20).json()
    except Exception:
        return pd.DataFrame()
    rows = []
    for ath in resp.get("athletes", []):
        injuries = ath.get("injuries", [])
        inj_status = injuries[0].get("status", "") if injuries else ""
        rows.append({
            "PLAYER_ID": str(ath["id"]),
            "PLAYER_NAME": ath.get("fullName", "Unknown"),
            "POSITION": ath.get("position", {}).get("abbreviation", "F"),
            "INJURY_STATUS": inj_status,
        })
    return pd.DataFrame(rows)


@st.cache_data(ttl=900)
def fetch_player_gamelog(player_id: str) -> pd.DataFrame:
    """Fetches real 2026-27 regular-season game logs for a player, including Home/Away."""
    url = f"{ESPN_WEB_BASE}/athletes/{player_id}/gamelog"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20).json()
    except Exception:
        return pd.DataFrame()
    labels = resp.get("labels", [])
    events_meta = resp.get("events", {})
    log_rows = []

    for st_block in resp.get("seasonTypes", []):
        if "Regular Season" not in st_block.get("displayName", ""):
            continue
        for cat in st_block.get("categories", []):
            for ev in cat.get("events", []):
                ev_id = str(ev.get("eventId", ""))
                stats_arr = ev.get("stats", [])
                if not stats_arr or len(stats_arr) != len(labels):
                    continue
                stat_map = dict(zip(labels, stats_arr))
                ev_info = events_meta.get(ev_id, {})
                opp_abbr = ev_info.get("opponent", {}).get("abbreviation", "OPP").upper()
                at_vs = str(ev_info.get("atVs", "vs")).strip()
                is_home = at_vs.lower() == "vs"

                def parse_val(val):
                    try:
                        return float(str(val).split("-")[0])
                    except Exception:
                        return 0.0

                pts = parse_val(stat_map.get("PTS", 0))
                reb = parse_val(stat_map.get("REB", 0))
                ast = parse_val(stat_map.get("AST", 0))
                fg3m = parse_val(stat_map.get("3PT", "0-0"))
                minutes = parse_val(stat_map.get("MIN", 0))

                log_rows.append({
                    "GAME_ID": ev_id,
                    "GAME_DATE": ev_info.get("gameDate", "")[:10],
                    "MATCHUP": f"{at_vs} {opp_abbr}",
                    "IS_HOME": is_home,
                    "OPP_ABBR": opp_abbr,
                    "MIN": int(round(minutes)),
                    "PTS": int(round(pts)),
                    "REB": int(round(reb)),
                    "AST": int(round(ast)),
                    "FG3M": int(round(fg3m)),
                    "PRA": int(round(pts + reb + ast)),
                    "PR": int(round(pts + reb)),
                    "PA": int(round(pts + ast)),
                    "RA": int(round(reb + ast)),
                })

    if not log_rows:
        return pd.DataFrame()
    return (
        pd.DataFrame(log_rows)
        .drop_duplicates(subset=["GAME_ID"])
        .sort_values("GAME_DATE", ascending=False)
        .reset_index(drop=True)
    )


@st.cache_data(ttl=900)
def build_team_player_summary(team_id: str, team_abbr: str) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Builds per-game, per-minute, median, and last-5 averages for ALL rotation players on a team."""
    roster_df = fetch_team_roster(team_id)
    summary_rows = []
    logs_by_player = {}

    for _, r in roster_df.iterrows():
        pid = r["PLAYER_ID"]
        logs = fetch_player_gamelog(pid)
        logs_by_player[pid] = logs
        if logs.empty:
            continue
        avg_min = round(logs["MIN"].mean(), 1)
        if avg_min < 8.0:
            continue
        l5 = logs.head(5)
        tot_min = max(1.0, float(logs["MIN"].sum()))
        summary_rows.append({
            "PLAYER_ID": pid,
            "PLAYER_NAME": r["PLAYER_NAME"],
            "TEAM_ABBR": team_abbr,
            "POSITION": r["POSITION"],
            "INJURY": r["INJURY_STATUS"],
            "GP": len(logs),
            "MIN": avg_min,
            "L5_MIN": round(l5["MIN"].mean(), 1),
            "PTS": round(logs["PTS"].mean(), 1),
            "REB": round(logs["REB"].mean(), 1),
            "AST": round(logs["AST"].mean(), 1),
            "FG3M": round(logs["FG3M"].mean(), 1),
            "PRA": round(logs["PRA"].mean(), 1),
            "PTS_PM": round(float(logs["PTS"].sum()) / tot_min, 3),
            "REB_PM": round(float(logs["REB"].sum()) / tot_min, 3),
            "AST_PM": round(float(logs["AST"].sum()) / tot_min, 3),
            "FG3M_PM": round(float(logs["FG3M"].sum()) / tot_min, 3),
            "L5_PTS": round(l5["PTS"].mean(), 1),
            "L5_REB": round(l5["REB"].mean(), 1),
            "L5_AST": round(l5["AST"].mean(), 1),
        })

    df_sum = pd.DataFrame(summary_rows)
    if not df_sum.empty:
        df_sum = df_sum.sort_values("MIN", ascending=False).reset_index(drop=True)
    return df_sum, logs_by_player


@st.cache_data(ttl=900)
def build_league_position_allowed_matrix(teams_df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregates actual opponent box-score stats surrendered by each team by position group (G / F / C),
    including single stats (PTS, REB, AST, 3PM) AND true combo stats (PRA, PR, PA, RA).
    SOFT_RK: #1 = most surrendered (softest matchup), #30 = fewest surrendered (toughest matchup).
    TOUGH_RK: #1 = fewest surrendered (toughest matchup), #30 = most surrendered (softest matchup).
    """
    all_logs = []
    for _, t_row in teams_df.iterrows():
        tid = t_row["TEAM_ID"]
        roster = fetch_team_roster(tid)
        if roster.empty:
            continue
        pos_map = {
            str(r["PLAYER_ID"]): pos_bucket(r["POSITION"])
            for _, r in roster.iterrows()
        }
        for pid, p_pos in pos_map.items():
            logs = fetch_player_gamelog(pid)
            if logs.empty:
                continue
            tmp = logs[["GAME_ID", "OPP_ABBR", "PTS", "REB", "AST", "FG3M", "PRA", "PR", "PA", "RA"]].copy()
            tmp["POS_GROUP"] = p_pos
            all_logs.append(tmp)

    if not all_logs:
        return pd.DataFrame()

    combined = pd.concat(all_logs, ignore_index=True)
    game_pos_totals = (
        combined.groupby(["OPP_ABBR", "GAME_ID", "POS_GROUP"], as_index=False)
        .agg(
            G_PTS=("PTS", "sum"),
            G_REB=("REB", "sum"),
            G_AST=("AST", "sum"),
            G_3PM=("FG3M", "sum"),
            G_PRA=("PRA", "sum"),
            G_PR=("PR", "sum"),
            G_PA=("PA", "sum"),
            G_RA=("RA", "sum"),
        )
    )
    games_per_def = (
        combined.groupby("OPP_ABBR")["GAME_ID"]
        .nunique()
        .reset_index(name="DEF_GP")
    )

    pos_avgs = (
        game_pos_totals.groupby(["OPP_ABBR", "POS_GROUP"], as_index=False)
        .agg(
            TOT_PTS=("G_PTS", "sum"),
            TOT_REB=("G_REB", "sum"),
            TOT_AST=("G_AST", "sum"),
            TOT_3PM=("G_3PM", "sum"),
            TOT_PRA=("G_PRA", "sum"),
            TOT_PR=("G_PR", "sum"),
            TOT_PA=("G_PA", "sum"),
            TOT_RA=("G_RA", "sum"),
        )
        .merge(games_per_def, on="OPP_ABBR", how="left")
    )
    pos_avgs["DEF_GP"] = pos_avgs["DEF_GP"].clip(lower=1)
    for col, out_col in [
        ("TOT_PTS", "PTS_ALWD"),
        ("TOT_REB", "REB_ALWD"),
        ("TOT_AST", "AST_ALWD"),
        ("TOT_3PM", "3PM_ALWD"),
        ("TOT_PRA", "PRA_ALWD"),
        ("TOT_PR", "PR_ALWD"),
        ("TOT_PA", "PA_ALWD"),
        ("TOT_RA", "RA_ALWD"),
    ]:
        pos_avgs[out_col] = (pos_avgs[col] / pos_avgs["DEF_GP"]).round(1)

    for metric in ["PTS_ALWD", "REB_ALWD", "AST_ALWD", "3PM_ALWD", "PRA_ALWD", "PR_ALWD", "PA_ALWD", "RA_ALWD"]:
        # #1 Softest = Most given up
        pos_avgs[f"{metric}_SOFT_RK"] = (
            pos_avgs.groupby("POS_GROUP")[metric]
            .rank(ascending=False, method="min")
            .astype(int)
        )
        # #1 Toughest = Least given up
        pos_avgs[f"{metric}_TOUGH_RK"] = (
            pos_avgs.groupby("POS_GROUP")[metric]
            .rank(ascending=True, method="min")
            .astype(int)
        )

    pos_avgs = pos_avgs.merge(
        teams_df[["TEAM_ABBR", "TEAM_NAME", "OPP_PTS", "DEF_TOUGHNESS_RK", "DEF_SOFTNESS_RK"]],
        left_on="OPP_ABBR",
        right_on="TEAM_ABBR",
        how="inner",
    )
    return pos_avgs


def format_matchup_grade(score: float) -> str:
    if score >= 85:
        return "A+"
    if score >= 78:
        return "A"
    if score >= 72:
        return "A-"
    if score >= 66:
        return "B+"
    if score >= 60:
        return "B"
    if score >= 54:
        return "B-"
    if score >= 47:
        return "C+"
    if score >= 40:
        return "C"
    if score >= 33:
        return "C-"
    if score >= 25:
        return "D+"
    return "D"


def best_position_by_market_against_opp(
    opp_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Shows the #1 Best Position (G, F, or C) to attack against an opponent for EVERY market:
    Points, Rebounds, Assists, 3PT Made, PRA, PR, PA, and RA.
    Note: SOFT_RK #1 = most surrendered (softest), #30 = fewest surrendered (toughest).
    """
    opp_abbr = str(opp_row["TEAM_ABBR"]).upper()
    sub_mat = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == opp_abbr] if not pos_matrix_df.empty else pd.DataFrame()
    if sub_mat.empty:
        return pd.DataFrame()

    pos_labels = {
        "G": "Guards (G)",
        "F": "Forwards (F)",
        "C": "Centers (C)",
    }

    markets = [
        ("Points (PTS)", "PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS_ALWD_TOUGH_RK"),
        ("Rebounds (REB)", "REB_ALWD", "REB_ALWD_SOFT_RK", "REB_ALWD_TOUGH_RK"),
        ("Assists (AST)", "AST_ALWD", "AST_ALWD_SOFT_RK", "AST_ALWD_TOUGH_RK"),
        ("3-Pointers (FG3M)", "3PM_ALWD", "3PM_ALWD_SOFT_RK", "3PM_ALWD_TOUGH_RK"),
        ("Pts + Reb + Ast (PRA)", "PRA_ALWD", "PRA_ALWD_SOFT_RK", "PRA_ALWD_TOUGH_RK"),
        ("Pts + Reb (PR)", "PR_ALWD", "PR_ALWD_SOFT_RK", "PR_ALWD_TOUGH_RK"),
        ("Pts + Ast (PA)", "PA_ALWD", "PA_ALWD_SOFT_RK", "PA_ALWD_TOUGH_RK"),
        ("Reb + Ast (RA)", "RA_ALWD", "RA_ALWD_SOFT_RK", "RA_ALWD_TOUGH_RK"),
    ]

    rows = []
    for m_label, val_col, soft_col, tough_col in markets:
        # Sort so softest rank (#1 = most given up) comes first
        ordered = sub_mat.sort_values([soft_col, val_col], ascending=[True, False]).reset_index(drop=True)
        best = ordered.iloc[0]
        second = ordered.iloc[1] if len(ordered) > 1 else best

        soft_rk = int(best[soft_col])
        tough_rk = int(best[tough_col])
        val = float(best[val_col])
        pg = best["POS_GROUP"]

        if soft_rk <= 8:
            verdict = "🟢 SMASH TARGET"
        elif soft_rk <= 16:
            verdict = "🟡 SOLID / LEAN OVER"
        else:
            verdict = "🔴 TOUGH / FADE"

        rows.append({
            "Stat Market": m_label,
            "Best Position to Target": pos_labels.get(pg, pg),
            "Given Up / Game": val,
            "League Soft Rank (#1=Softest)": f"#{soft_rk} Soft (#{tough_rk} Tough)",
            "Runner-Up Position": f"{pos_labels.get(second['POS_GROUP'], second['POS_GROUP'])} (#{int(second[soft_col])} Soft, {float(second[val_col]):.1f}/G)",
            "Matchup Verdict": verdict,
        })

    return pd.DataFrame(rows)


def best_position_against_opp(
    opp_players_df: pd.DataFrame,
    opp_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    selected_stat_col: str = "PTS",
) -> pd.DataFrame:
    """Ranks Guard, Forward, and Center positions by real stats surrendered by OPP for the active market."""
    if opp_players_df.empty:
        return pd.DataFrame()

    opp_abbr = str(opp_row["TEAM_ABBR"]).upper()
    sub_mat = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == opp_abbr] if not pos_matrix_df.empty else pd.DataFrame()
    val_col, soft_rk_col, tough_rk_col = POS_ALLOWED_COL_MAP.get(
        selected_stat_col, ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS_ALWD_TOUGH_RK")
    )

    pos_meta = [
        ("G", "Guards (PG / SG)", "Perimeter scorers, pull-up guards & playmakers"),
        ("F", "Forwards (SF / PF)", "Wing scorers, versatile forwards & rebounding wings"),
        ("C", "Centers (C)", "Interior bigs, rim runners & glass cleaners"),
    ]

    rows = []
    for pg, label, focus in pos_meta:
        m_row = sub_mat[sub_mat["POS_GROUP"] == pg]
        if not m_row.empty:
            mr = m_row.iloc[0]
            sel_val = float(mr[val_col])
            pts_alwd = float(mr["PTS_ALWD"])
            reb_alwd = float(mr["REB_ALWD"])
            ast_alwd = float(mr["AST_ALWD"])
            tpm_alwd = float(mr["3PM_ALWD"])
            soft_rk = int(mr[soft_rk_col])
            tough_rk = int(mr[tough_rk_col])
        else:
            sel_val = pts_alwd = reb_alwd = ast_alwd = tpm_alwd = 0.0
            soft_rk = tough_rk = 15

        if soft_rk <= 8:
            verdict = "🟢 SMASH / TARGET"
        elif soft_rk <= 16:
            verdict = "🟡 SOLID / LEAN OVER"
        else:
            verdict = "🔴 TOUGH / FADE"

        rows.append({
            "Pos": pg,
            "Position": label,
            f"{selected_stat_col} Given Up": sel_val,
            "PTS": pts_alwd,
            "REB": reb_alwd,
            "AST": ast_alwd,
            "3PM": tpm_alwd,
            "Soft Rank (#1=Softest)": f"#{soft_rk} Soft (#{tough_rk} Tough)",
            "Matchup Verdict": verdict,
            "Best Target": focus,
            "_soft_rk": soft_rk,
        })

    out = pd.DataFrame(rows).sort_values(["_soft_rk", f"{selected_stat_col} Given Up"], ascending=[True, False]).drop(columns=["_soft_rk"]).reset_index(drop=True)
    out.insert(0, "Rank", [f"#{i + 1}" for i in range(len(out))])
    return out


def compute_vacancy_boosts(team_players: pd.DataFrame, out_names: list[str]) -> tuple[dict, dict, dict, dict, dict, list[str]]:
    """
    Computes per-minute + usage-based vacancy boosts when teammates are OUT,
    including projected extra minutes and per-stat boosts (PTS, REB, AST, FG3M).
    """
    pts_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    reb_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    ast_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    fg3_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    min_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    notes = []

    if not out_names or team_players.empty:
        return pts_b, reb_b, ast_b, fg3_b, min_b, notes

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_names)]
    act_df = team_players[~team_players["PLAYER_NAME"].isin(out_names)]
    if out_df.empty or act_df.empty:
        return pts_b, reb_b, ast_b, fg3_b, min_b, notes

    for _, out_p in out_df.iterrows():
        o_pos = pos_bucket(out_p["POSITION"])
        notes.append(
            f"{out_p['PLAYER_NAME']} ({out_p['POSITION']}) OUT → frees {out_p['MIN']} MPG | "
            f"{out_p['PTS']} PPG, {out_p['REB']} RPG, {out_p['AST']} APG"
        )
        same_p = act_df[act_df["POSITION"].apply(pos_bucket) == o_pos]
        other_p = act_df[act_df["POSITION"].apply(pos_bucket) != o_pos]
        s_min = same_p["MIN"].sum() if not same_p.empty else 0.0
        o_min = other_p["MIN"].sum() if not other_p.empty else 0.0

        for _, a_p in act_df.iterrows():
            aid = a_p["PLAYER_ID"]
            a_pos = pos_bucket(a_p["POSITION"])
            if a_pos == o_pos and s_min > 0:
                w = 0.72 * (a_p["MIN"] / s_min) + (0.28 * (a_p["MIN"] / o_min) if o_min > 0 else 0.0)
            elif o_min > 0:
                w = 0.28 * (a_p["MIN"] / o_min) + (0.72 * (a_p["MIN"] / s_min) if s_min > 0 else 0.0)
            else:
                w = a_p["MIN"] / max(1.0, act_df["MIN"].sum())

            extra_min = min(5.5, out_p["MIN"] * 0.35 * w)
            min_b[aid] += extra_min

            # Combine per-minute production on extra minutes + usage share of vacated stats
            pts_pm = float(a_p.get("PTS_PM", a_p["PTS"] / max(1.0, a_p["MIN"])))
            reb_pm = float(a_p.get("REB_PM", a_p["REB"] / max(1.0, a_p["MIN"])))
            ast_pm = float(a_p.get("AST_PM", a_p["AST"] / max(1.0, a_p["MIN"])))
            fg3_pm = float(a_p.get("FG3M_PM", a_p["FG3M"] / max(1.0, a_p["MIN"])))

            pts_b[aid] += (extra_min * pts_pm * 0.65) + (out_p["PTS"] * 0.16 * w)
            reb_b[aid] += (extra_min * reb_pm * 0.65) + (out_p["REB"] * 0.16 * w)
            ast_b[aid] += (extra_min * ast_pm * 0.65) + (out_p["AST"] * 0.16 * w)
            fg3_b[aid] += (extra_min * fg3_pm * 0.65) + (out_p["FG3M"] * 0.16 * w)

    return pts_b, reb_b, ast_b, fg3_b, min_b, notes


def evaluate_player_line_likelihood(
    player_row: pd.Series,
    logs: pd.DataFrame,
    stat_col: str,
    line: float,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    pts_boost: float,
    reb_boost: float,
    ast_boost: float,
    fg3_boost: float = 0.0,
    min_boost: float = 0.0,
    is_home_game: bool | None = None,
) -> dict:
    """
    Computes calibrated per-player likelihood (%) using:
    - Season, Last 10, Last 5, and H2H hit rates
    - Median & floor consistency (prevents outlier-inflated averages)
    - Per-minute baseline + vacancy boost + recent minutes trend
    - Exact Position-vs-Opponent stat allowed rank (#1 Softest to #30 Toughest)
    - Home/Away split adjustment & Sample-Size confidence shrinkage
    - Automated ESPN Style & Tendency fit
    """
    p_pos = pos_bucket(player_row["POSITION"])
    opp_abbr = str(def_team_row["TEAM_ABBR"]).upper()
    arch = infer_player_archetype(player_row, logs)

    def_soft_rk = int(def_team_row["DEF_SOFTNESS_RK"])
    def_tough_rk = int(def_team_row["DEF_TOUGHNESS_RK"])

    pos_soft_rk = 15
    pos_tough_rk = 16
    pos_alwd_val = 0.0
    pos_league_avg = 0.0

    if not pos_matrix_df.empty:
        val_col, soft_col, tough_col = POS_ALLOWED_COL_MAP.get(
            stat_col, ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS_ALWD_TOUGH_RK")
        )
        pos_all_teams = pos_matrix_df[pos_matrix_df["POS_GROUP"] == p_pos]
        if not pos_all_teams.empty and val_col in pos_all_teams.columns:
            pos_league_avg = round(float(pos_all_teams[val_col].mean()), 1)

        m_sub = pos_all_teams[pos_all_teams["OPP_ABBR"] == opp_abbr]
        if not m_sub.empty:
            mr = m_sub.iloc[0]
            pos_alwd_val = float(mr[val_col])
            pos_soft_rk = int(mr[soft_col])
            pos_tough_rk = int(mr[tough_col])

    scheme_adj, scheme_reasons, detected_tags = compute_automated_scheme_fit(arch, def_team_row, pos_matrix_df)

    if logs.empty or stat_col not in logs.columns:
        return {
            "line_used": line,
            "season_hr_str": "0/0 (0.0%)",
            "l10_hr_str": "0/0 (0.0%)",
            "l5_hr_str": "0/0 (0.0%)",
            "l5_dots": "-----",
            "h2h_str": "0/0 (N/A)",
            "season_avg": 0.0,
            "median_val": 0.0,
            "l5_avg": 0.0,
            "proj_val": 0.0,
            "likelihood_pct": 0.0,
            "grade": "D",
            "archetype": arch,
            "detected_tags": detected_tags,
            "def_soft_rk": def_soft_rk,
            "def_tough_rk": def_tough_rk,
            "pos_soft_rk": pos_soft_rk,
            "pos_tough_rk": pos_tough_rk,
            "pos_alwd_val": pos_alwd_val,
            "pos_league_avg": pos_league_avg,
            "sample_badge": "Low Sample (0 GP)",
            "verdict": "⚪ NO LOGS",
            "reason": "No game log data available",
            "why_bullets": ["No 2026–27 game logs available yet for this player."],
        }

    n_all = len(logs)
    hits_all = int((logs[stat_col] > line).sum())
    s_rate = hits_all / n_all

    l10 = logs.head(10)
    l10_hits = int((l10[stat_col] > line).sum())
    l10_rate = l10_hits / max(1, len(l10))

    l5 = logs.head(5)
    l5_hits = int((l5[stat_col] > line).sum())
    l5_rate = l5_hits / max(1, len(l5))
    l5_dots = "".join(["🟢" if v > line else "🔴" for v in l5[stat_col].tolist()])

    h2h_logs = logs[logs["OPP_ABBR"] == opp_abbr]
    if not h2h_logs.empty:
        h2h_hits = int((h2h_logs[stat_col] > line).sum())
        h2h_rate = h2h_hits / len(h2h_logs)
        h2h_str = f"{h2h_hits}/{len(h2h_logs)} ({h2h_rate * 100:.0f}%)"
    else:
        h2h_rate = s_rate
        h2h_str = "0/0 (First H2H)"

    season_avg = round(float(logs[stat_col].mean()), 1)
    median_val = round(float(logs[stat_col].median()), 1)
    l5_avg = round(float(l5[stat_col].mean()), 1)
    std_val = float(logs[stat_col].std()) if n_all > 1 else 0.0

    # Minutes trend & per-minute baseline
    season_min = max(1.0, float(logs["MIN"].mean()))
    l5_min = float(l5["MIN"].mean())
    proj_min = min(41.0, (0.65 * season_min) + (0.35 * l5_min) + min_boost)
    stat_per_min = float(logs[stat_col].sum()) / max(1.0, float(logs["MIN"].sum()))
    per_min_base = stat_per_min * proj_min

    # Home / Away split check
    venue_adj = 0.0
    venue_note = ""
    if is_home_game is not None and "IS_HOME" in logs.columns:
        v_logs = logs[logs["IS_HOME"] == is_home_game]
        if len(v_logs) >= 3:
            v_avg = float(v_logs[stat_col].mean())
            v_hr = int((v_logs[stat_col] > line).sum()) / len(v_logs)
            venue_adj = max(-0.03, min(0.03, (v_hr - s_rate) * 0.15))
            v_label = "Home" if is_home_game else "Away"
            venue_note = f"{v_label} split: {v_avg:.1f} avg ({int((v_logs[stat_col] > line).sum())}/{len(v_logs)} hit rate)"

    boost_val = 0.0
    if stat_col == "PTS":
        boost_val = pts_boost
    elif stat_col == "REB":
        boost_val = reb_boost
    elif stat_col == "AST":
        boost_val = ast_boost
    elif stat_col == "FG3M":
        boost_val = fg3_boost
    elif stat_col == "PRA":
        boost_val = pts_boost + reb_boost + ast_boost
    elif stat_col == "PR":
        boost_val = pts_boost + reb_boost
    elif stat_col == "PA":
        boost_val = pts_boost + ast_boost
    elif stat_col == "RA":
        boost_val = reb_boost + ast_boost

    # Positional matchup multiplier: #1 Softest boosts projection, #30 Toughest trims projection
    pos_ratio = (pos_alwd_val / pos_league_avg) if (pos_alwd_val > 0 and pos_league_avg > 0) else 1.0
    pos_matchup_mult = max(0.90, min(1.12, 1.0 + (pos_ratio - 1.0) * 0.45))

    blended_base = (0.55 * per_min_base) + (0.30 * l5_avg) + (0.15 * median_val)
    scheme_pts_boost = round(scheme_adj * max(2.0, line * 0.25), 1) if stat_col in ("PTS", "PRA", "PR", "PA") else 0.0
    proj_val = round((blended_base * pos_matchup_mult) + boost_val + scheme_pts_boost, 1)

    # Smooth sigmoid-style projection edge around line
    scale_denom = max(1.2, std_val * 0.85, line * 0.22)
    z_edge = (proj_val - line) / scale_denom
    proj_prob = 1.0 / (1.0 + math.exp(-1.35 * z_edge))

    # Position vs Opponent rank adjustment (#1 Softest = +0.065, #30 Toughest = -0.065)
    pos_adj = ((15.5 - pos_soft_rk) / 14.5) * 0.065
    # Overall defense rank adjustment (#1 Softest = +0.03, #30 Toughest = -0.03)
    def_adj = ((15.5 - def_soft_rk) / 14.5) * 0.03
    # Median floor check: if median is below line while mean is above, penalize outlier reliance
    median_adj = 0.015 if median_val > line else (-0.02 if season_avg > line and median_val < line else 0.0)

    raw_prob = (
        (0.30 * s_rate)
        + (0.25 * l10_rate)
        + (0.12 * h2h_rate)
        + (0.33 * proj_prob)
        + pos_adj
        + def_adj
        + scheme_adj
        + venue_adj
        + median_adj
    )

    # Sample-size confidence regression toward 50% for small sample sizes (< 12 GP)
    conf_weight = min(1.0, n_all / 12.0)
    calibrated_prob = (conf_weight * raw_prob) + ((1.0 - conf_weight) * 0.50)

    likelihood_pct = round(max(4.0, min(94.0, calibrated_prob * 100)), 1)
    grade = format_matchup_grade(likelihood_pct)

    if n_all >= 15:
        sample_badge = f"High Sample ({n_all} GP)"
    elif n_all >= 8:
        sample_badge = f"Solid Sample ({n_all} GP)"
    else:
        sample_badge = f"Small Sample ({n_all} GP)"

    if likelihood_pct >= 62.0 and proj_val >= line:
        verdict = "🟢 GOOD BET / LIKELY TO HIT"
    elif likelihood_pct <= 42.0 or proj_val < (line - 1.5):
        verdict = "🔴 TOUGH / UNLIKELY"
    else:
        verdict = "🟡 COIN FLIP / LEAN"

    tags_disp = ", ".join(detected_tags) if detected_tags else "Neutral / Balanced ESPN Profile"
    pos_diff_str = f"vs {pos_league_avg} lg avg" if pos_league_avg > 0 else ""

    why_bullets = [
        f"**Averages, Median & Projection:** Season avg is **{season_avg}** (Median **{median_val}**), Last 5 avg is **{l5_avg}** ({l5_dots}), projected at **{proj_val}** vs line **{line}** ({sample_badge}).",
        f"**Hit Rates:** Season **{hits_all}/{n_all} ({s_rate * 100:.0f}%)**, Last 10 **{l10_hits}/{len(l10)} ({l10_rate * 100:.0f}%)**, H2H vs `{opp_abbr}` **{h2h_str}**"
        + (f" • {venue_note}." if venue_note else "."),
        f"**Position vs Team Matchup ({p_pos} vs `{opp_abbr}`):** `{opp_abbr}` ranks **#{pos_soft_rk} Softest** (#{pos_tough_rk} Toughest) against **{p_pos}** in **{stat_col}** — giving up **{pos_alwd_val} {stat_col}/G** ({pos_diff_str}), and **#{def_soft_rk} Softest** overall ({def_team_row['OPP_PTS']} OPP PPG).",
        f"**Auto ESPN Style & Tendency Fit ({arch} | {tags_disp}):** "
        + ("; ".join(scheme_reasons) if scheme_reasons else "Neutral fit from ESPN team & positional stats")
        + f" (fit shift: {scheme_adj * 100:+.1f}%).",
    ]

    if boost_val >= 0.4 or min_boost >= 0.8:
        why_bullets.append(
            f"**Teammate Vacancy & Minutes Boost:** +{boost_val:.1f} {stat_col} and +{min_boost:.1f} projected min ({proj_min:.1f} proj MPG) from ruled-out teammates."
        )

    short_reasons = [
        f"Proj {proj_val} (Med {median_val}) vs {line}",
        f"#{pos_soft_rk} Soft vs {p_pos} ({pos_alwd_val} {stat_col}/G)",
        f"L10 {l10_hits}/{len(l10)}",
    ]
    if scheme_reasons:
        short_reasons.append(scheme_reasons[0])

    return {
        "line_used": line,
        "season_hr_str": f"{hits_all}/{n_all} ({s_rate * 100:.1f}%)",
        "l10_hr_str": f"{l10_hits}/{len(l10)} ({l10_rate * 100:.0f}%)",
        "l5_hr_str": f"{l5_hits}/{len(l5)} ({l5_rate * 100:.0f}%)",
        "l5_dots": l5_dots,
        "h2h_str": h2h_str,
        "season_avg": season_avg,
        "median_val": median_val,
        "l5_avg": l5_avg,
        "proj_val": proj_val,
        "likelihood_pct": likelihood_pct,
        "grade": grade,
        "archetype": arch,
        "detected_tags": detected_tags,
        "def_soft_rk": def_soft_rk,
        "def_tough_rk": def_tough_rk,
        "pos_soft_rk": pos_soft_rk,
        "pos_tough_rk": pos_tough_rk,
        "pos_alwd_val": pos_alwd_val,
        "pos_league_avg": pos_league_avg,
        "sample_badge": sample_badge,
        "verdict": verdict,
        "reason": " • ".join(short_reasons),
        "why_bullets": why_bullets,
    }


def prob_to_american_odds(prob: float) -> str:
    if prob <= 0.01:
        return "+9900"
    if prob >= 0.99:
        return "-9900"
    if prob >= 0.5:
        return f"{-round((prob / (1.0 - prob)) * 100)}"
    return f"+{round(((1.0 - prob) / prob) * 100)}"


def build_ladder_table(stat_col: str, base_line: float, logs: pd.DataFrame) -> pd.DataFrame:
    step = LADDER_STEP_MAP.get(stat_col, 1.0)
    floor_line = max(0.5, base_line - step)
    rungs = [
        ("Rung 1: Safe Floor", floor_line),
        ("Rung 2: Main Line", base_line),
        ("Rung 3: Stretch (+1 Step)", base_line + step),
        ("Rung 4: Ceiling (+2 Steps)", base_line + (2 * step)),
    ]
    rows = []
    for label, lv in rungs:
        if logs.empty or stat_col not in logs.columns:
            s_rate, l10_rate, l5_rate = 0.0, 0.0, 0.0
            s_str = l10_str = l5_str = "0/0 (0.0%)"
        else:
            s_hits = int((logs[stat_col] > lv).sum())
            s_rate = s_hits / len(logs)
            s_str = f"{s_hits}/{len(logs)} ({s_rate * 100:.1f}%)"

            l10 = logs.head(10)
            l10_hits = int((l10[stat_col] > lv).sum())
            l10_rate = l10_hits / max(1, len(l10))
            l10_str = f"{l10_hits}/{len(l10)} ({l10_rate * 100:.0f}%)"

            l5 = logs.head(5)
            l5_hits = int((l5[stat_col] > lv).sum())
            l5_rate = l5_hits / max(1, len(l5))
            l5_str = f"{l5_hits}/{len(l5)} ({l5_rate * 100:.0f}%)"

        milestone = math.floor(lv) + 1
        rows.append({
            "Ladder Tier": label,
            "Target": f"{milestone}+ {stat_col} (Over {lv})",
            "Line": lv,
            "Season Hit Rate": s_str,
            "Last 10 Hit Rate": l10_str,
            "Last 5 Hit Rate": l5_str,
            "Fair Odds (Season)": prob_to_american_odds(s_rate),
            "Season Rate Raw": s_rate,
            "L10 Rate Raw": l10_rate,
        })
    return pd.DataFrame(rows)


def render_app():
    st.title("🏀 NBA Pre-Game Matchup, Ladder & Parlay Analyzer")
    st.caption("15-min live ESPN refresh • Position-vs-Opponent stats (PTS, REB, AST, 3PM, PRA) • Auto Weakness Scanner & Calibrated 'Why' Breakdown.")

    with st.sidebar:
        st.header("⚙️ Matchup Setup")
        if st.button("🔄 Refresh ESPN Data Now", use_container_width=True):
            st.cache_data.clear()
            st.rerun()

    with st.spinner("Loading 2026–27 NBA standings and team stats from ESPN..."):
        try:
            teams_df = fetch_espn_teams_and_standings()
        except Exception as e:
            st.error(f"Could not load NBA standings from ESPN: {e}")
            return

    if teams_df.empty:
        st.error("No NBA teams returned from ESPN.")
        return

    team_names = teams_df["TEAM_NAME"].tolist()
    team_map = {r["TEAM_NAME"]: r for _, r in teams_df.iterrows()}

    def_idx = team_names.index("Atlanta Hawks") if "Atlanta Hawks" in team_names else 0
    bos_idx = team_names.index("Boston Celtics") if "Boston Celtics" in team_names else min(1, len(team_names) - 1)

    with st.sidebar:
        away_name = st.selectbox("Away Team", team_names, index=def_idx)
        home_name = st.selectbox("Home Team", team_names, index=bos_idx)

    if away_name == home_name:
        st.warning("Select two different teams to analyze a matchup.")
        return

    away_row = team_map[away_name]
    home_row = team_map[home_name]

    with st.spinner(f"Fetching real 2026–27 game logs for all players on {away_name} and {home_name}..."):
        away_players, away_logs_map = build_team_player_summary(away_row["TEAM_ID"], away_row["TEAM_ABBR"])
        home_players, home_logs_map = build_team_player_summary(home_row["TEAM_ID"], home_row["TEAM_ABBR"])

    all_logs_map = {**away_logs_map, **home_logs_map}

    default_out_away = (
        away_players[away_players["INJURY"].astype(str).str.upper() == "OUT"]["PLAYER_NAME"].tolist()
        if not away_players.empty and "INJURY" in away_players.columns
        else []
    )
    default_out_home = (
        home_players[home_players["INJURY"].astype(str).str.upper() == "OUT"]["PLAYER_NAME"].tolist()
        if not home_players.empty and "INJURY" in home_players.columns
        else []
    )

    with st.sidebar:
        st.markdown("### 🏥 Ruled OUT Players")
        out_away = st.multiselect(
            f"{away_name} OUT",
            away_players["PLAYER_NAME"].tolist() if not away_players.empty else [],
            default=default_out_away,
        )
        out_home = st.multiselect(
            f"{home_name} OUT",
            home_players["PLAYER_NAME"].tolist() if not home_players.empty else [],
            default=default_out_home,
        )

        st.markdown("---")
        st.markdown(f"### 🎟️ Active Parlay Slip ({len(st.session_state.parlay_legs)} Legs)")
        if st.session_state.parlay_legs:
            teams_in_slip = [leg["team"] for leg in st.session_state.parlay_legs]
            if len(teams_in_slip) != len(set(teams_in_slip)):
                st.warning("⚠️ Same-team legs detected — check shot/usage correlation.")
            for i, leg in enumerate(st.session_state.parlay_legs):
                st.caption(f"{i + 1}. {leg['player']} ({leg['team']}) — Over {leg['line']} {leg['stat_col']}")
            if st.button("🗑️ Clear Slip", use_container_width=True):
                st.session_state.parlay_legs = []
                st.rerun()
        else:
            st.caption("No legs added yet.")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"{away_row['TEAM_ABBR']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
    k2.metric(f"{home_row['TEAM_ABBR']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
    k3.metric(f"{away_row['TEAM_ABBR']} OPP PPG", f"{away_row['OPP_PTS']} (#{away_row['DEF_SOFTNESS_RK']} Soft)")
    k4.metric(f"{home_row['TEAM_ABBR']} OPP PPG", f"{home_row['OPP_PTS']} (#{home_row['DEF_SOFTNESS_RK']} Soft)")

    active_away = away_players[~away_players["PLAYER_NAME"].isin(out_away)].copy() if not away_players.empty else pd.DataFrame()
    active_home = home_players[~home_players["PLAYER_NAME"].isin(out_home)].copy() if not home_players.empty else pd.DataFrame()
    all_active_df = pd.concat([active_away, active_home], ignore_index=True)

    tab1, tab2, tab3, tab4 = st.tabs([
        "🎯 All Players Verdict & Why (Auto ESPN Fit)",
        "🛡️ Best Positions & Team Weaknesses",
        "🪜 Ladder & Parlay Builder",
        "👤 Per-Person Deep Dive & Why",
    ])

    with tab1:
        with st.spinner("Computing league-wide positional points/rebounds/assists/3PM given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🚨 Exploitable Team Weaknesses & Best Positions to Attack")
        wk_c1, wk_c2 = st.columns(2)
        with wk_c1:
            h_tags, h_ev, h_weak = infer_team_tendencies_and_weaknesses(home_row, pos_matrix_df)
            st.markdown(f"#### Weaknesses of **{home_name} (`{home_row['TEAM_ABBR']}`)** — Target `{away_row['TEAM_ABBR']}` Players")
            if h_weak:
                st.dataframe(pd.DataFrame(h_weak), use_container_width=True, hide_index=True)
            else:
                st.info(f"`{home_row['TEAM_ABBR']}` has no top-10 defensive weaknesses (#{home_row['DEF_TOUGHNESS_RK']} toughest defense).")
            with st.expander(f"🏆 Best Position vs `{home_row['TEAM_ABBR']}` for Every Stat (PTS, REB, AST, 3PM, PRA)", expanded=True):
                st.dataframe(best_position_by_market_against_opp(home_row, pos_matrix_df), use_container_width=True, hide_index=True)

        with wk_c2:
            a_tags, a_ev, a_weak = infer_team_tendencies_and_weaknesses(away_row, pos_matrix_df)
            st.markdown(f"#### Weaknesses of **{away_name} (`{away_row['TEAM_ABBR']}`)** — Target `{home_row['TEAM_ABBR']}` Players")
            if a_weak:
                st.dataframe(pd.DataFrame(a_weak), use_container_width=True, hide_index=True)
            else:
                st.info(f"`{away_row['TEAM_ABBR']}` has no top-10 defensive weaknesses (#{away_row['DEF_TOUGHNESS_RK']} toughest defense).")
            with st.expander(f"🏆 Best Position vs `{away_row['TEAM_ABBR']}` for Every Stat (PTS, REB, AST, 3PM, PRA)", expanded=True):
                st.dataframe(best_position_by_market_against_opp(away_row, pos_matrix_df), use_container_width=True, hide_index=True)

        st.markdown("---")
        st.subheader("📊 All Active Players — Good Bet / Hit Likelihood & Why")

        f1, f2, f3, f4 = st.columns([2, 2, 2, 1])
        with f1:
            board_scope = st.selectbox(
                "Teams to Show",
                [
                    f"Both Teams ({away_row['TEAM_ABBR']} & {home_row['TEAM_ABBR']})",
                    f"{away_name} (vs. {home_row['TEAM_ABBR']})",
                    f"{home_name} (vs. {away_row['TEAM_ABBR']})",
                ],
                key="board_scope",
            )
        with f2:
            board_market_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="board_mkt")
        with f3:
            line_mode = st.selectbox(
                "Line Mode",
                ["Auto Realistic Line per Player (Season Avg .5)", "Fixed Custom Line for All"],
                key="line_mode",
            )
        with f4:
            custom_fixed_line = st.number_input(
                "Custom Line",
                min_value=0.5,
                max_value=75.0,
                value=19.5,
                step=0.5,
                disabled=(line_mode != "Fixed Custom Line for All"),
                key="board_line",
            )

        board_stat = PROP_STAT_MAP[board_market_label]

        away_pts_b, away_reb_b, away_ast_b, away_fg3_b, away_min_b, away_vac_notes = compute_vacancy_boosts(away_players, out_away)
        home_pts_b, home_reb_b, home_ast_b, home_fg3_b, home_min_b, home_vac_notes = compute_vacancy_boosts(home_players, out_home)
        for n in away_vac_notes + home_vac_notes:
            st.caption(f"🩺 {n}")

        eval_batches = []
        if board_scope.startswith("Both Teams") or board_scope.startswith(away_name):
            eval_batches.append((active_away, home_row, away_pts_b, away_reb_b, away_ast_b, away_fg3_b, away_min_b, False))
        if board_scope.startswith("Both Teams") or board_scope.startswith(home_name):
            eval_batches.append((active_home, away_row, home_pts_b, home_reb_b, home_ast_b, home_fg3_b, home_min_b, True))

        ranked_rows = []
        all_player_details = []
        for roster_df, opp_def_row, pts_b, reb_b, ast_b, fg3_b, min_b, is_home_flag in eval_batches:
            for _, p_row in roster_df.iterrows():
                pid = p_row["PLAYER_ID"]
                p_logs = all_logs_map.get(pid, pd.DataFrame())
                p_line = (
                    smart_player_line(p_logs, board_stat)
                    if line_mode.startswith("Auto Realistic")
                    else float(custom_fixed_line)
                )
                res = evaluate_player_line_likelihood(
                    p_row,
                    p_logs,
                    board_stat,
                    p_line,
                    opp_def_row,
                    pos_matrix_df,
                    pts_b.get(pid, 0.0),
                    reb_b.get(pid, 0.0),
                    ast_b.get(pid, 0.0),
                    fg3_b.get(pid, 0.0),
                    min_b.get(pid, 0.0),
                    is_home_game=is_home_flag,
                )
                all_player_details.append((p_row, opp_def_row, res))
                ranked_rows.append({
                    "Player": p_row["PLAYER_NAME"],
                    "Team": f"{p_row['TEAM_ABBR']} vs {opp_def_row['TEAM_ABBR']}",
                    "Pos": f"{p_row['POSITION']} ({pos_bucket(p_row['POSITION'])})",
                    "Pos vs OPP": f"#{res['pos_soft_rk']} Soft ({res['pos_alwd_val']} {board_stat}/G)",
                    "Auto Style": res["archetype"],
                    "Line": p_line,
                    "Avg / Med": f"{res['season_avg']} / {res['median_val']}",
                    "L5 Avg": f"{res['l5_avg']} {res['l5_dots']}",
                    "Proj": res["proj_val"],
                    "Season HR": res["season_hr_str"],
                    "L10 HR": res["l10_hr_str"],
                    "H2H": res["h2h_str"],
                    "Hit Likelihood (%)": res["likelihood_pct"],
                    "Grade": res["grade"],
                    "Verdict": res["verdict"],
                    "Why (Summary)": res["reason"],
                })

        ranked_df = pd.DataFrame(ranked_rows)
        if not ranked_df.empty:
            ranked_df = ranked_df.sort_values("Hit Likelihood (%)", ascending=False).reset_index(drop=True)
            st.dataframe(
                ranked_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Hit Likelihood (%)": st.column_config.ProgressColumn(
                        "Hit Likelihood (%)", min_value=0, max_value=100, format="%.1f%%"
                    )
                },
            )

            st.markdown("#### 🔍 Full 'Why' Breakdown for Every Active Player (Sorted Best-to-Worst)")
            all_player_details.sort(key=lambda item: item[2]["likelihood_pct"], reverse=True)
            for idx_p, (p_row, opp_def_row, d) in enumerate(all_player_details):
                header_txt = (
                    f"{p_row['PLAYER_NAME']} ({p_row['TEAM_ABBR']} vs {opp_def_row['TEAM_ABBR']}) | "
                    f"Over {d['line_used']} {board_stat} — {d['verdict']} ({d['likelihood_pct']}% | Grade {d['grade']})"
                )
                with st.expander(header_txt, expanded=(idx_p < 5)):
                    for b in d["why_bullets"]:
                        st.markdown(f"* {b}")

        st.markdown("---")
        pos_c1, pos_c2 = st.columns(2)
        with pos_c1:
            st.subheader(f"🛡️ Position Rank vs `{home_row['TEAM_ABBR']}` ({board_stat})")
            st.dataframe(best_position_against_opp(active_away, home_row, pos_matrix_df, board_stat), use_container_width=True, hide_index=True)
        with pos_c2:
            st.subheader(f"🛡️ Position Rank vs `{away_row['TEAM_ABBR']}` ({board_stat})")
            st.dataframe(best_position_against_opp(active_home, away_row, pos_matrix_df, board_stat), use_container_width=True, hide_index=True)

    with tab2:
        with st.spinner("Computing league-wide positional points/rebounds/assists/3PM given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🚨 Side-by-Side Team Weakness & Best Position Matrix")
        m_c1, m_c2 = st.columns(2)
        with m_c1:
            st.markdown(f"### `{home_row['TEAM_ABBR']}` Defensive Vulnerability by Market")
            st.dataframe(best_position_by_market_against_opp(home_row, pos_matrix_df), use_container_width=True, hide_index=True)
        with m_c2:
            st.markdown(f"### `{away_row['TEAM_ABBR']}` Defensive Vulnerability by Market")
            st.dataframe(best_position_by_market_against_opp(away_row, pos_matrix_df), use_container_width=True, hide_index=True)

        st.markdown("---")
        st.subheader("🛡️ League Defense & Offense Rankings (#1 Softest = Most Given Up)")
        board_metric = st.radio(
            "Select Team Board",
            [
                "Defense: Softest-to-Toughest (Most Points Allowed First)",
                "Defense: Toughest-to-Softest (Fewest Points Allowed First)",
                "Offense: Highest-to-Lowest Scoring (Most PPG First)",
            ],
            horizontal=True,
        )

        if board_metric.startswith("Defense: Softest"):
            t_board = teams_df.sort_values("OPP_PTS", ascending=False).reset_index(drop=True)
        elif board_metric.startswith("Defense: Toughest"):
            t_board = teams_df.sort_values("OPP_PTS", ascending=True).reset_index(drop=True)
        else:
            t_board = teams_df.sort_values("PTS", ascending=False).reset_index(drop=True)

        t_board.insert(0, "Rank #", [f"#{i + 1}" for i in range(len(t_board))])
        t_board["Top Weaknesses"] = t_board.apply(
            lambda r: ", ".join([w["Weakness"] for w in infer_team_tendencies_and_weaknesses(r, pos_matrix_df)[2][:3]]) or "No Top-10 Weaknesses",
            axis=1,
        )
        st.dataframe(
            t_board[[
                "Rank #",
                "TEAM_NAME",
                "TEAM_ABBR",
                "W",
                "L",
                "PTS",
                "OPP_PTS",
                "DEF_SOFTNESS_RK",
                "DEF_TOUGHNESS_RK",
                "Top Weaknesses",
            ]],
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("---")
        st.subheader("🎯 Stats Given Up by Position (G / F / C) Across All 30 Teams")
        c_sel1, c_sel2, c_sel3 = st.columns(3)
        with c_sel1:
            pos_filter = st.selectbox("Position Bucket", ["G (Guards)", "F (Forwards)", "C (Centers)"])
        with c_sel2:
            stat_alwd_choice = st.selectbox(
                "Stat Given Up",
                [
                    "Points (PTS_ALWD)",
                    "Rebounds (REB_ALWD)",
                    "Assists (AST_ALWD)",
                    "3-Pointers (3PM_ALWD)",
                    "PRA (PRA_ALWD)",
                    "PR (PR_ALWD)",
                    "PA (PA_ALWD)",
                    "RA (RA_ALWD)",
                ],
            )
        with c_sel3:
            rank_order = st.selectbox("Order", ["Most Given Up First (#1 Softest → #30)", "Least Given Up First (#1 Toughest → #30)"])

        pg_code = pos_filter.split(" ")[0]
        col_code = stat_alwd_choice.split("(")[1].replace(")", "")
        rk_col_soft = f"{col_code}_SOFT_RK"
        rk_col_tough = f"{col_code}_TOUGH_RK"

        if not pos_matrix_df.empty:
            pm_view = pos_matrix_df[pos_matrix_df["POS_GROUP"] == pg_code].copy()
            pm_view = pm_view.sort_values(col_code, ascending=rank_order.startswith("Least")).reset_index(drop=True)
            pm_view.insert(0, "Order #", [f"#{i + 1}" for i in range(len(pm_view))])
            st.dataframe(
                pm_view[[
                    "Order #",
                    "TEAM_NAME",
                    "TEAM_ABBR",
                    "DEF_GP",
                    "PTS_ALWD",
                    "REB_ALWD",
                    "AST_ALWD",
                    "3PM_ALWD",
                    "PRA_ALWD",
                    rk_col_soft,
                    rk_col_tough,
                ]],
                use_container_width=True,
                hide_index=True,
            )

    with tab3:
        st.subheader("🪜 Multi-Rung Ladder & Parlay Builder")
        if all_active_df.empty:
            st.warning("No active players available.")
        else:
            active_names = all_active_df["PLAYER_NAME"].tolist()
            l1, l2, l3 = st.columns([2, 2, 1])
            with l1:
                lad_p_name = st.selectbox("Select Player", active_names, key="lad_p")
            with l2:
                lad_m_label = st.selectbox("Select Market", list(PROP_STAT_MAP.keys()), key="lad_m")

            p_info = all_active_df[all_active_df["PLAYER_NAME"] == lad_p_name].iloc[0]
            l_stat = PROP_STAT_MAP[lad_m_label]
            p_logs = all_logs_map.get(p_info["PLAYER_ID"], pd.DataFrame())
            auto_lad_line = smart_player_line(p_logs, l_stat)

            with l3:
                lad_base = st.number_input("Base Line", min_value=0.5, max_value=75.0, value=float(auto_lad_line), step=0.5, key=f"lad_b_{p_info['PLAYER_ID']}_{l_stat}")

            lad_table = build_ladder_table(l_stat, lad_base, p_logs)

            st.dataframe(
                lad_table[["Ladder Tier", "Target", "Season Hit Rate", "Last 10 Hit Rate", "Last 5 Hit Rate", "Fair Odds (Season)"]],
                use_container_width=True,
                hide_index=True,
            )

            st.markdown("**Add Rung to Parlay Slip:**")
            add_cols = st.columns(4)
            for i, r in lad_table.iterrows():
                with add_cols[i]:
                    if st.button(f"➕ {r['Target']}", key=f"btn_{i}_{p_info['PLAYER_ID']}_{l_stat}_{r['Line']}", use_container_width=True):
                        st.session_state.parlay_legs.append({
                            "player": lad_p_name,
                            "team": p_info["TEAM_ABBR"],
                            "stat_col": l_stat,
                            "line": float(r["Line"]),
                            "target_label": r["Target"],
                            "season_rate": float(r["Season Rate Raw"]),
                            "l10_rate": float(r["L10 Rate Raw"]),
                            "season_str": r["Season Hit Rate"],
                            "l10_str": r["Last 10 Hit Rate"],
                        })
                        st.rerun()

        st.markdown("---")
        st.subheader("🎟️ Parlay Slip Hit-Rate Summary")
        if not st.session_state.parlay_legs:
            st.info("No legs in your slip yet.")
        else:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Leg": idx + 1,
                        "Player": leg["player"],
                        "Team": leg["team"],
                        "Pick": leg["target_label"],
                        "Season HR": leg["season_str"],
                        "L10 HR": leg["l10_str"],
                        "Fair Odds": prob_to_american_odds(leg["season_rate"]),
                    }
                    for idx, leg in enumerate(st.session_state.parlay_legs)
                ]),
                use_container_width=True,
                hide_index=True,
            )
            c_s = 1.0
            c_10 = 1.0
            for leg in st.session_state.parlay_legs:
                c_s *= leg["season_rate"]
                c_10 *= leg["l10_rate"]

            pm1, pm2, pm3 = st.columns(3)
            pm1.metric("Combined Hit Rate (Season)", f"{c_s * 100:.1f}%")
            pm2.metric("Combined Hit Rate (Last 10)", f"{c_10 * 100:.1f}%")
            pm3.metric("Implied Fair Odds", prob_to_american_odds(c_s))

    with tab4:
        with st.spinner("Computing league-wide positional points/rebounds/assists/3PM given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("👤 Per-Person Deep Dive & Why (Auto ESPN Fit)")
        if all_active_df.empty:
            st.warning("No active players available.")
        else:
            s1, s2, s3 = st.columns([2, 2, 1])
            with s1:
                person_name = st.selectbox("Pick Player", all_active_df["PLAYER_NAME"].tolist(), key="person_sel")
            with s2:
                person_mkt_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="person_mkt")

            p_row = all_active_df[all_active_df["PLAYER_NAME"] == person_name].iloc[0]
            p_stat = PROP_STAT_MAP[person_mkt_label]
            p_logs = all_logs_map.get(p_row["PLAYER_ID"], pd.DataFrame()).copy()
            auto_p_line = smart_player_line(p_logs, p_stat)

            with s3:
                person_line = st.number_input(
                    "Sportsbook Line",
                    min_value=0.5,
                    max_value=75.0,
                    value=float(auto_p_line),
                    step=0.5,
                    key=f"person_line_{p_row['PLAYER_ID']}_{p_stat}",
                )

            is_away_p = p_row["TEAM_ABBR"] == away_row["TEAM_ABBR"]
            opp_row_p = home_row if is_away_p else away_row

            p_pts_b, p_reb_b, p_ast_b, p_fg3_b, p_min_b, _ = compute_vacancy_boosts(
                away_players if is_away_p else home_players,
                out_away if is_away_p else out_home,
            )
            pid_p = p_row["PLAYER_ID"]

            detail = evaluate_player_line_likelihood(
                p_row,
                p_logs,
                p_stat,
                person_line,
                opp_row_p,
                pos_matrix_df,
                p_pts_b.get(pid_p, 0.0),
                p_reb_b.get(pid_p, 0.0),
                p_ast_b.get(pid_p, 0.0),
                p_fg3_b.get(pid_p, 0.0),
                p_min_b.get(pid_p, 0.0),
                is_home_game=(not is_away_p),
            )

            st.markdown(
                f"### {person_name} (`{p_row['TEAM_ABBR']}` • `{p_row['POSITION']}` • `{detail['archetype']}`) — {detail['verdict']} ({detail['likelihood_pct']}% | Grade `{detail['grade']}`)"
            )
            for b in detail["why_bullets"]:
                st.markdown(f"* {b}")

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Beat-Line Likelihood", f"{detail['likelihood_pct']}%")
            m2.metric("Season Hit Rate", detail["season_hr_str"])
            m3.metric("Last 10 Hit Rate", detail["l10_hr_str"])
            m4.metric(f"H2H vs {opp_row_p['TEAM_ABBR']}", detail["h2h_str"])
            m5.metric(f"{p_stat} Avg | Med | L5", f"{detail['season_avg']} | {detail['median_val']} | {detail['l5_avg']}")

            if not p_logs.empty and p_stat in p_logs.columns:
                p_logs["Result"] = p_logs[p_stat].apply(lambda v: "✅ HIT OVER" if v > person_line else "❌ MISSED")
                base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
                extra_cols = [p_stat] if p_stat not in base_cols else []
                st.dataframe(p_logs[base_cols + extra_cols + ["Result"]], use_container_width=True, hide_index=True)


if __name__ == "__main__":
    render_app()
'''

with open("app.py", "w", encoding="utf-8") as f:
    f.write(upgraded_code)

compile(upgraded_code, "app.py", "exec")
print("Upgraded app.py compiled cleanly. Line count:", len(upgraded_code.splitlines()))