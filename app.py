enhanced_code = '''import math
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


def pos_bucket(pos_str: str) -> str:
    p = str(pos_str).upper()
    if "C" in p and "G" not in p:
        return "C"
    if "F" in p:
        return "F"
    return "G"


def smart_player_line(logs: pd.DataFrame, stat_col: str) -> float:
    """Computes a realistic sportsbook-style .5 line anchored between median and mean."""
    if logs.empty or stat_col not in logs.columns:
        return 0.5
    med_val = float(logs[stat_col].median())
    avg_val = float(logs[stat_col].mean())
    anchor = (0.55 * med_val) + (0.45 * avg_val)
    base_half = math.floor(anchor) + 0.5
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


def infer_team_tendencies_from_stats(team_row: pd.Series, pos_matrix_df: pd.DataFrame) -> tuple[list[str], list[str]]:
    """
    Automatically derives opponent defensive/game tendencies & clear weaknesses purely from
    ESPN standings & positional stats allowed (including combo stats).
    Returns (auto_tags, clear_weakness_bullets).
    """
    tags = []
    weaknesses = []

    opp_ppg = float(team_row.get("OPP_PTS", 112.0))
    team_ppg = float(team_row.get("PTS", 112.0))
    def_soft_rk = int(team_row.get("DEF_SOFTNESS_RK", 15))
    pace_soft_rk = int(team_row.get("PACE_SOFTNESS_RK", 15))
    abbr = str(team_row.get("TEAM_ABBR", "OPP")).upper()

    if pace_soft_rk <= 10 or (team_ppg + opp_ppg) >= 230.0:
        tags.append("High-Pace Shootout / Fast Tempo")
        weaknesses.append(f"Fast Tempo / High Total: {team_ppg + opp_ppg:.1f} combined PPG (#{pace_soft_rk} fastest scoring environment)")
    elif pace_soft_rk >= 23 or (team_ppg + opp_ppg) <= 217.0:
        weaknesses.append(f"Slow / Grind-It-Out Pace: {team_ppg + opp_ppg:.1f} combined PPG (#{pace_soft_rk} pace rank — watch volume)")

    if def_soft_rk >= 20 or opp_ppg >= 115.0:
        tags.append("Gives up Transition / Fastbreak")
        weaknesses.append(f"Leaky Overall Defense: Allows {opp_ppg:.1f} OPP PPG (#{def_soft_rk} softest out of 30)")
    elif def_soft_rk <= 7:
        weaknesses.append(f"Stingy Overall Defense: Allows just {opp_ppg:.1f} OPP PPG (#{def_soft_rk} softest / Top-7 toughest)")

    if not pos_matrix_df.empty:
        sub = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == abbr]
        if not sub.empty:
            pos_label_map = {"G": "Guards (G)", "F": "Forwards (F)", "C": "Centers (C)"}
            stat_checks = [
                ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "Points"),
                ("REB_ALWD", "REB_ALWD_SOFT_RK", "Rebounds"),
                ("AST_ALWD", "AST_ALWD_SOFT_RK", "Assists"),
                ("3PM_ALWD", "3PM_ALWD_SOFT_RK", "3-Pointers Made"),
                ("PRA_ALWD", "PRA_ALWD_SOFT_RK", "PRA"),
            ]
            # Sort positional vulnerabilities from softest (#30) down
            vuln_hits = []
            for _, r in sub.iterrows():
                pg = r["POS_GROUP"]
                for val_c, rk_c, s_name in stat_checks:
                    rk_val = int(r[rk_c])
                    if rk_val >= 20:
                        vuln_hits.append((rk_val, pg, s_name, float(r[val_c])))
            vuln_hits.sort(key=lambda x: x[0], reverse=True)
            for rk_val, pg, s_name, avg_alwd in vuln_hits[:5]:
                weaknesses.append(
                    f"Weak vs {pos_label_map.get(pg, pg)} {s_name}: Allows {avg_alwd:.1f}/G (#{rk_val} softest in NBA)"
                )

            f_row = sub[sub["POS_GROUP"] == "F"]
            c_row = sub[sub["POS_GROUP"] == "C"]
            g_row = sub[sub["POS_GROUP"] == "G"]

            if not f_row.empty and int(f_row.iloc[0]["PTS_ALWD_SOFT_RK"]) >= 20:
                tags.append("Gives up Physical / Paint Forwards")
            if not c_row.empty and int(c_row.iloc[0]["REB_ALWD_SOFT_RK"]) >= 20:
                tags.append("Vulnerable on Offensive Glass / Second Chance")
            if not g_row.empty:
                gr = g_row.iloc[0]
                if int(gr["3PM_ALWD_SOFT_RK"]) >= 20:
                    tags.append("Over-helps / Opens Kickout 3s")
                elif int(gr["PTS_ALWD_SOFT_RK"]) >= 20:
                    tags.append("Drops / Soft vs Pull-Up & Midrange")

    if not weaknesses:
        weaknesses.append("No major positional leaks (#20+ soft); plays balanced defensive coverage.")

    dedup_tags = list(dict.fromkeys(tags))
    return dedup_tags, weaknesses


def compute_automated_scheme_fit(
    archetype: str,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
) -> tuple[float, list[str], list[str]]:
    """
    Automatically computes style/tendency adjustment from ESPN team & positional stats.
    Returns (adjustment_prob, matching_reasons, detected_team_tags).
    """
    detected_tags, _ = infer_team_tendencies_from_stats(def_team_row, pos_matrix_df)
    adj = 0.0
    reasons = []
    tags_set = set(detected_tags)

    fit_rules = {
        "Physical / Paint Forward": {
            "Gives up Physical / Paint Forwards": (0.055, "ESPN stats: OPP allows high PTS to Forwards"),
            "Vulnerable on Offensive Glass / Second Chance": (0.02, "ESPN stats: OPP soft on big/glass production"),
            "Over-helps / Opens Kickout 3s": (0.02, "ESPN stats: OPP leaks perimeter 3PM"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "Transition / Slasher": {
            "Gives up Transition / Fastbreak": (0.06, "ESPN stats: OPP surrenders high PPG (#softest defense)"),
            "High-Pace Shootout / Fast Tempo": (0.03, "ESPN stats: fast scoring tempo"),
        },
        "Perimeter / 3-Level Scorer": {
            "Drops / Soft vs Pull-Up & Midrange": (0.055, "ESPN stats: OPP allows elevated Guard scoring"),
            "Gives up Transition / Fastbreak": (0.025, "ESPN stats: soft overall PPG allowed"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "High-Usage Playmaker / Hub": {
            "Over-helps / Opens Kickout 3s": (0.05, "ESPN stats: OPP leaks 3PM (kickout/drive-and-kick profile)"),
            "Gives up Transition / Fastbreak": (0.025, "ESPN stats: soft overall scoring defense"),
            "High-Pace Shootout / Fast Tempo": (0.025, "ESPN stats: high-scoring tempo"),
        },
        "Stretch / Catch-and-Shoot Wing": {
            "Over-helps / Opens Kickout 3s": (0.065, "ESPN stats: OPP surrenders high 3PM volume"),
            "High-Pace Shootout / Fast Tempo": (0.015, "ESPN stats: high-scoring tempo"),
        },
        "Interior Big / Rim Runner": {
            "Vulnerable on Offensive Glass / Second Chance": (0.06, "ESPN stats: OPP allows high Center REB"),
            "Gives up Physical / Paint Forwards": (0.035, "ESPN stats: OPP allows high Forward scoring"),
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
        adj -= 0.025
        reasons.append(f"ESPN stats: stingy overall defense (#{def_tough_rk} fewest OPP PPG allowed)")

    adj = max(-0.07, min(0.095, adj))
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
    df["DEF_TOUGHNESS_RK"] = df["OPP_PTS"].rank(ascending=True, method="min").astype(int)
    df["DEF_SOFTNESS_RK"] = df["OPP_PTS"].rank(ascending=False, method="min").astype(int)
    df["OFF_RANK_HIGH_TO_LOW"] = df["PTS"].rank(ascending=False, method="min").astype(int)
    df["PACE_SOFTNESS_RK"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=False, method="min").astype(int)
    return df


@st.cache_data(ttl=900)
def fetch_team_roster(team_id: str) -> pd.DataFrame:
    """Fetches current active roster and injury flags for a team."""
    url = f"{ESPN_BASE}/teams/{team_id}/roster"
    resp = requests.get(url, headers=HEADERS, timeout=20).json()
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
    """Fetches real 2026-27 regular-season game logs for a player."""
    url = f"{ESPN_WEB_BASE}/athletes/{player_id}/gamelog"
    resp = requests.get(url, headers=HEADERS, timeout=20).json()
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
                at_vs = ev_info.get("atVs", "vs")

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
    """Builds per-game, per-minute, and last-5 averages for ALL rotation players on a team."""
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
    """Aggregates actual opponent box-score stats (including combo stats PR/PA/RA/PRA) surrendered by position group."""
    all_logs = []
    for _, t_row in teams_df.iterrows():
        tid = t_row["TEAM_ID"]
        roster = fetch_team_roster(tid)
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
        pos_avgs[f"{metric}_SOFT_RK"] = (
            pos_avgs.groupby("POS_GROUP")[metric]
            .rank(ascending=False, method="min")
            .astype(int)
        )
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


def best_position_by_stat_against_opp(
    opp_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
) -> pd.DataFrame:
    """
    Identifies the SINGLE BEST position (G, F, or C) to attack against `opp_row`
    for EACH stat category: Points, Rebounds, Assists, 3PT Made, PRA, PR, PA, and RA.
    """
    opp_abbr = str(opp_row["TEAM_ABBR"]).upper()
    sub_mat = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == opp_abbr] if not pos_matrix_df.empty else pd.DataFrame()
    if sub_mat.empty:
        return pd.DataFrame()

    pos_full = {
        "G": "Guards (PG / SG)",
        "F": "Forwards (SF / PF)",
        "C": "Centers (C)",
    }

    stat_defs = [
        ("Points (PTS)", "PTS_ALWD", "PTS_ALWD_SOFT_RK"),
        ("Rebounds (REB)", "REB_ALWD", "REB_ALWD_SOFT_RK"),
        ("Assists (AST)", "AST_ALWD", "AST_ALWD_SOFT_RK"),
        ("3-Pointers Made (3PM)", "3PM_ALWD", "3PM_ALWD_SOFT_RK"),
        ("Pts + Reb + Ast (PRA)", "PRA_ALWD", "PRA_ALWD_SOFT_RK"),
        ("Pts + Reb (PR)", "PR_ALWD", "PR_ALWD_SOFT_RK"),
        ("Pts + Ast (PA)", "PA_ALWD", "PA_ALWD_SOFT_RK"),
        ("Reb + Ast (RA)", "RA_ALWD", "RA_ALWD_SOFT_RK"),
    ]

    rows = []
    for stat_label, val_col, soft_rk_col in stat_defs:
        # Sort by Softest Rank descending (#30 = softest defense against that position/stat)
        ranked = sub_mat.sort_values([soft_rk_col, val_col], ascending=[False, False]).reset_index(drop=True)
        best = ranked.iloc[0]
        second = ranked.iloc[1] if len(ranked) > 1 else best

        best_pg = best["POS_GROUP"]
        best_rk = int(best[soft_rk_col])
        best_val = float(best[val_col])
        runner_pg = second["POS_GROUP"]
        runner_rk = int(second[soft_rk_col])

        if best_rk >= 22:
            spot_tag = "🟢 SMASH SPOT"
        elif best_rk >= 15:
            spot_tag = "🟡 LEAN OVER"
        else:
            spot_tag = "🔴 TOUGH MATCHUP"

        rows.append({
            "Stat Market": stat_label,
            "Best Position to Target": f"{pos_full.get(best_pg, best_pg)}",
            f"{opp_abbr} Given Up / G": best_val,
            "Softness Rank (#30=Softest)": f"#{best_rk} Softest",
            "Spot Rating": spot_tag,
            "2nd Best Position": f"{runner_pg} (#{runner_rk} Soft)",
        })

    return pd.DataFrame(rows)


def best_position_against_opp(
    opp_players_df: pd.DataFrame,
    opp_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
) -> pd.DataFrame:
    """Ranks Guard, Forward, and Center positions by real points/rebounds/assists surrendered by OPP."""
    if opp_players_df.empty:
        return pd.DataFrame()

    opp_abbr = str(opp_row["TEAM_ABBR"]).upper()
    sub_mat = pos_matrix_df[pos_matrix_df["OPP_ABBR"] == opp_abbr] if not pos_matrix_df.empty else pd.DataFrame()

    pos_meta = [
        ("G", "Guards (PG / SG)", "PTS_ALWD", "PTS_ALWD_SOFT_RK", "Perimeter scorers, pull-up guards & playmakers"),
        ("F", "Forwards (SF / PF)", "PTS_ALWD", "PTS_ALWD_SOFT_RK", "Wing scorers, versatile forwards & rebounding wings"),
        ("C", "Centers (C)", "REB_ALWD", "REB_ALWD_SOFT_RK", "Interior bigs, rim runners & glass cleaners"),
    ]

    rows = []
    for pg, label, primary_col, soft_rk_col, focus in pos_meta:
        m_row = sub_mat[sub_mat["POS_GROUP"] == pg]
        if not m_row.empty:
            mr = m_row.iloc[0]
            pts_alwd = float(mr["PTS_ALWD"])
            reb_alwd = float(mr["REB_ALWD"])
            ast_alwd = float(mr["AST_ALWD"])
            tpm_alwd = float(mr["3PM_ALWD"])
            soft_rk = int(mr[soft_rk_col])
            tough_rk = int(mr[f"{primary_col}_TOUGH_RK"])
        else:
            pts_alwd = reb_alwd = ast_alwd = tpm_alwd = 0.0
            soft_rk = tough_rk = 15

        if soft_rk >= 22:
            verdict = "🟢 SMASH / TARGET"
        elif soft_rk >= 15:
            verdict = "🟡 SOLID / LEAN OVER"
        else:
            verdict = "🔴 TOUGH / FADE"

        rows.append({
            "Pos": pg,
            "Position": label,
            "PTS Given Up": pts_alwd,
            "REB Given Up": reb_alwd,
            "AST Given Up": ast_alwd,
            "3PM Given Up": tpm_alwd,
            "OPP Soft Rank (#30=Softest)": f"#{soft_rk} Soft (#{tough_rk} Tough)",
            "Matchup Verdict": verdict,
            "Best Target": focus,
        })

    out = pd.DataFrame(rows).sort_values("PTS Given Up", ascending=False).reset_index(drop=True)
    out.insert(0, "Rank", [f"#{i + 1}" for i in range(len(out))])
    return out


def compute_vacancy_boosts(team_players: pd.DataFrame, out_names: list[str]) -> tuple[dict, dict, dict, dict, list[str]]:
    """
    Computes per-minute-weighted vacancy boosts when teammates are ruled OUT.
    Returns (pts_boost, reb_boost, ast_boost, min_boost, notes).
    """
    pts_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    reb_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    ast_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    min_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    notes = []

    if not out_names or team_players.empty:
        return pts_b, reb_b, ast_b, min_b, notes

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_names)]
    act_df = team_players[~team_players["PLAYER_NAME"].isin(out_names)]
    if out_df.empty or act_df.empty:
        return pts_b, reb_b, ast_b, min_b, notes

    for _, out_p in out_df.iterrows():
        o_pos = pos_bucket(out_p["POSITION"])
        notes.append(
            f"{out_p['PLAYER_NAME']} ({out_p['POSITION']}) OUT → frees {out_p['MIN']} MPG, {out_p['PTS']} PPG, {out_p['REB']} RPG, {out_p['AST']} APG"
        )
        same_p = act_df[act_df["POSITION"].apply(pos_bucket) == o_pos]
        other_p = act_df[act_df["POSITION"].apply(pos_bucket) != o_pos]
        s_min = same_p["MIN"].sum() if not same_p.empty else 0.0
        o_min = other_p["MIN"].sum() if not other_p.empty else 0.0

        for _, a_p in act_df.iterrows():
            aid = a_p["PLAYER_ID"]
            a_pos = pos_bucket(a_p["POSITION"])
            if a_pos == o_pos and s_min > 0:
                w = 0.70 * (a_p["MIN"] / s_min) + (0.30 * (a_p["MIN"] / o_min) if o_min > 0 else 0.0)
            elif o_min > 0:
                w = 0.30 * (a_p["MIN"] / o_min) + (0.70 * (a_p["MIN"] / s_min) if s_min > 0 else 0.0)
            else:
                w = a_p["MIN"] / act_df["MIN"].sum()

            # Redistribute ~25% of vacated minutes (capped at +4.5 min per player) + per-minute rate boost
            added_min = min(4.5, out_p["MIN"] * 0.25 * w)
            min_b[aid] += added_min
            p_min = max(12.0, float(a_p["MIN"]))
            pts_b[aid] += (float(a_p["PTS"]) / p_min) * added_min + (out_p["PTS"] * 0.14 * w)
            reb_b[aid] += (float(a_p["REB"]) / p_min) * added_min + (out_p["REB"] * 0.14 * w)
            ast_b[aid] += (float(a_p["AST"]) / p_min) * added_min + (out_p["AST"] * 0.14 * w)

    return pts_b, reb_b, ast_b, min_b, notes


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
    min_boost: float = 0.0,
) -> dict:
    """
    Computes improved per-player likelihood (%) to beat `line` using:
    - Player position vs opponent team's exact stat allowed to that position (including true combo stats)
    - Median & consistency floor check (reducing boom-or-bust mean traps)
    - Recent minutes trend & per-minute vacancy boost
    - Season, L10, L5, and H2H hit rates + automated ESPN scheme fit
    """
    p_pos = pos_bucket(player_row["POSITION"])
    opp_abbr = str(def_team_row["TEAM_ABBR"]).upper()
    arch = infer_player_archetype(player_row, logs)

    def_soft_rk = int(def_team_row["DEF_SOFTNESS_RK"])
    def_tough_rk = int(def_team_row["DEF_TOUGHNESS_RK"])

    pos_soft_rk = 15
    pos_alwd_val = 0.0
    league_pos_avg = 0.0
    if not pos_matrix_df.empty:
        metric_map = {
            "PTS": ("PTS_ALWD", "PTS_ALWD_SOFT_RK"),
            "REB": ("REB_ALWD", "REB_ALWD_SOFT_RK"),
            "AST": ("AST_ALWD", "AST_ALWD_SOFT_RK"),
            "FG3M": ("3PM_ALWD", "3PM_ALWD_SOFT_RK"),
            "PRA": ("PRA_ALWD", "PRA_ALWD_SOFT_RK"),
            "PR": ("PR_ALWD", "PR_ALWD_SOFT_RK"),
            "PA": ("PA_ALWD", "PA_ALWD_SOFT_RK"),
            "RA": ("RA_ALWD", "RA_ALWD_SOFT_RK"),
        }
        val_col, rk_col = metric_map.get(stat_col, ("PTS_ALWD", "PTS_ALWD_SOFT_RK"))
        pos_all_teams = pos_matrix_df[pos_matrix_df["POS_GROUP"] == p_pos]
        if not pos_all_teams.empty:
            league_pos_avg = round(float(pos_all_teams[val_col].mean()), 1)
        m_sub = pos_all_teams[pos_all_teams["OPP_ABBR"] == opp_abbr]
        if not m_sub.empty:
            mr = m_sub.iloc[0]
            pos_alwd_val = float(mr[val_col])
            pos_soft_rk = int(mr[rk_col])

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
            "pos_alwd_val": pos_alwd_val,
            "verdict": "⚪ NO LOGS",
            "reason": "No game log data available",
            "why_bullets": ["No 2026–27 game logs available yet for this player."],
        }

    n_all = len(logs)
    hits_all = int((logs[stat_col] > line).sum())
    s_rate = hits_all / n_all

    l10 = logs.head(10)
    l10_rate = int((l10[stat_col] > line).sum()) / max(1, len(l10))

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

    # Minutes trend adjustment (if L5 minutes differ significantly from season MPG)
    season_min = float(logs["MIN"].mean())
    l5_min = float(l5["MIN"].mean())
    min_ratio = max(0.85, min(1.15, l5_min / max(10.0, season_min)))
    min_trend_adj = (min_ratio - 1.0) * 0.25  # up to +/- 3.75%

    # Position vs OPP scaling factor: how much more/less the opponent gives up vs league average at this position
    pos_rel_diff = ((pos_alwd_val - league_pos_avg) / max(1.0, league_pos_avg)) if league_pos_avg > 0 else 0.0
    pos_stat_mult = 1.0 + max(-0.12, min(0.14, pos_rel_diff * 0.55))

    boost_val = 0.0
    if stat_col == "PTS":
        boost_val = pts_boost
    elif stat_col == "REB":
        boost_val = reb_boost
    elif stat_col == "AST":
        boost_val = ast_boost
    elif stat_col == "PRA":
        boost_val = pts_boost + reb_boost + ast_boost
    elif stat_col == "PR":
        boost_val = pts_boost + reb_boost
    elif stat_col == "PA":
        boost_val = pts_boost + ast_boost
    elif stat_col == "RA":
        boost_val = reb_boost + ast_boost
    elif stat_col == "FG3M":
        boost_val = (pts_boost / max(1.0, season_avg)) * 0.25 if season_avg > 0 else 0.0

    # Blend season average (65%) + L5 form (35%), scaled by opponent position softness, plus boosts
    blended_base = (0.65 * season_avg) + (0.35 * l5_avg)
    scheme_pts_boost = round(scheme_adj * max(2.5, line * 0.30), 1) if stat_col in ("PTS", "PRA", "PR", "PA") else 0.0
    proj_val = round((blended_base * pos_stat_mult) + boost_val + scheme_pts_boost, 1)
    proj_edge = (proj_val - line) / max(1.0, line)

    # Stronger weight on player's position vs opponent defense rank (#1 to #30)
    pos_adj = ((pos_soft_rk - 15.5) / 14.5) * 0.085
    def_adj = ((def_soft_rk - 15.5) / 14.5) * 0.03

    # Median stability check: penalize slightly if median is below line despite high mean
    median_adj = 0.02 if median_val > line else (-0.02 if median_val < (line - 1.0) else 0.0)

    # Sample size shrinkage toward 50% when GP < 8
    sample_conf = min(1.0, n_all / 8.0)

    raw_prob = (
        (0.32 * s_rate)
        + (0.26 * l10_rate)
        + (0.10 * l5_rate)
        + (0.12 * h2h_rate)
        + (0.20 * (0.5 + proj_edge))
        + pos_adj
        + def_adj
        + scheme_adj
        + min_trend_adj
        + median_adj
    )
    shrunk_prob = 0.5 + sample_conf * (raw_prob - 0.5)
    likelihood_pct = round(max(3.0, min(96.0, shrunk_prob * 100)), 1)
    grade = format_matchup_grade(likelihood_pct)

    if likelihood_pct >= 62.0 and proj_val >= line:
        verdict = "🟢 GOOD BET / LIKELY TO HIT"
    elif likelihood_pct <= 42.0 or proj_val < (line - 1.5):
        verdict = "🔴 TOUGH / UNLIKELY"
    else:
        verdict = "🟡 COIN FLIP / LEAN"

    tags_disp = ", ".join(detected_tags) if detected_tags else "Neutral / Balanced ESPN Profile"
    pos_vs_lg_txt = (
        f"vs {league_pos_avg} lg avg ({pos_rel_diff * 100:+.1f}%)" if league_pos_avg > 0 else ""
    )
    why_bullets = [
        f"**Averages & Projection:** Season avg is **{season_avg}** (median **{median_val}**), Last 5 avg is **{l5_avg}** ({l5_dots}), projected at **{proj_val}** vs line **{line}**.",
        f"**Hit Rates:** Season **{hits_all}/{n_all} ({s_rate * 100:.0f}%)**, Last 10 **{int((l10[stat_col] > line).sum())}/{len(l10)} ({l10_rate * 100:.0f}%)**, H2H vs `{opp_abbr}` **{h2h_str}**.",
        f"**Position & Defense Context ({p_pos} vs `{opp_abbr}`):** `{opp_abbr}` ranks **#{pos_soft_rk} Softest** against **{p_pos}** ({pos_alwd_val} {stat_col} allowed {pos_vs_lg_txt}) and **#{def_soft_rk} Softest** overall ({def_team_row['OPP_PTS']} OPP PPG).",
        f"**Auto ESPN Style & Tendency Fit ({arch} | {tags_disp}):** "
        + ("; ".join(scheme_reasons) if scheme_reasons else "Neutral fit from ESPN team & positional stats")
        + f" (fit shift: {scheme_adj * 100:+.1f}%).",
    ]

    if boost_val >= 0.6 or min_boost >= 0.8:
        why_bullets.append(
            f"**Teammate Vacancy Boost:** +{boost_val:.1f} expected {stat_col} boost (+{min_boost:.1f} projected min) from ruled-out teammates."
        )
    elif abs(l5_min - season_min) >= 2.5:
        why_bullets.append(
            f"**Minutes Trend:** Averaging **{l5_min:.1f} MPG** over Last 5 vs **{season_min:.1f} MPG** on the season."
        )

    short_reasons = [
        f"Proj {proj_val} vs {line}",
        f"L10 {int((l10[stat_col] > line).sum())}/{len(l10)}",
        f"#{pos_soft_rk} Soft vs {p_pos}",
    ]
    if scheme_reasons:
        short_reasons.append(scheme_reasons[0])

    return {
        "line_used": line,
        "season_hr_str": f"{hits_all}/{n_all} ({s_rate * 100:.1f}%)",
        "l10_hr_str": f"{int((l10[stat_col] > line).sum())}/{len(l10)} ({l10_rate * 100:.0f}%)",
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
        "pos_alwd_val": pos_alwd_val,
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
    st.caption("100% Automated from ESPN 2026–27 stats • Position-vs-Opponent stat scaling • Clear team weaknesses & best position per stat.")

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
        st.header("⚙️ Matchup Setup")
        if st.button("🔄 Refresh Live ESPN Data", use_container_width=True):
            st.cache_data.clear()
            st.rerun()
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
            if len(teams_in_slip) > len(set(teams_in_slip)):
                st.warning("⚠️ Same-team legs in slip (correlated shot/stat pie).")
            for i, leg in enumerate(st.session_state.parlay_legs):
                st.caption(f"{i + 1}. {leg['player']} — Over {leg['line']} {leg['stat_col']}")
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
        "🛡️ Defense / Offense Board & Auto Tendencies",
        "🪜 Ladder & Parlay Builder",
        "👤 Per-Person Deep Dive & Why",
    ])

    with tab1:
        with st.spinner("Computing league-wide positional points/rebounds/assists/3PM given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🚨 Team Weaknesses & Best Position to Target by Stat")
        wk1, wk2 = st.columns(2)
        with wk1:
            h_tags, h_weaknesses = infer_team_tendencies_from_stats(home_row, pos_matrix_df)
            st.markdown(f"#### 🛡️ {home_name} (`{home_row['TEAM_ABBR']}`) Weaknesses")
            st.caption(f"Tags: {', '.join(h_tags) if h_tags else 'Balanced / Tough ESPN Profile'}")
            for w_txt in h_weaknesses:
                st.markdown(f"* {w_txt}")
            st.markdown(f"**🎯 Best Position vs `{home_row['TEAM_ABBR']}` (For {away_row['TEAM_ABBR']} Players):**")
            st.dataframe(best_position_by_stat_against_opp(home_row, pos_matrix_df), use_container_width=True, hide_index=True)

        with wk2:
            a_tags, a_weaknesses = infer_team_tendencies_from_stats(away_row, pos_matrix_df)
            st.markdown(f"#### 🛡️ {away_name} (`{away_row['TEAM_ABBR']}`) Weaknesses")
            st.caption(f"Tags: {', '.join(a_tags) if a_tags else 'Balanced / Tough ESPN Profile'}")
            for w_txt in a_weaknesses:
                st.markdown(f"* {w_txt}")
            st.markdown(f"**🎯 Best Position vs `{away_row['TEAM_ABBR']}` (For {home_row['TEAM_ABBR']} Players):**")
            st.dataframe(best_position_by_stat_against_opp(away_row, pos_matrix_df), use_container_width=True, hide_index=True)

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
                ["Auto Realistic Line per Player (Median/Avg .5)", "Fixed Custom Line for All"],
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

        away_pts_b, away_reb_b, away_ast_b, away_min_b, away_vac_notes = compute_vacancy_boosts(away_players, out_away)
        home_pts_b, home_reb_b, home_ast_b, home_min_b, home_vac_notes = compute_vacancy_boosts(home_players, out_home)
        for n in away_vac_notes + home_vac_notes:
            st.caption(f"🩺 {n}")

        eval_batches = []
        if board_scope.startswith("Both Teams") or board_scope.startswith(away_name):
            eval_batches.append((active_away, home_row, away_pts_b, away_reb_b, away_ast_b, away_min_b))
        if board_scope.startswith("Both Teams") or board_scope.startswith(home_name):
            eval_batches.append((active_home, away_row, home_pts_b, home_reb_b, home_ast_b, home_min_b))

        ranked_rows = []
        all_player_details = []
        for roster_df, opp_def_row, pts_b, reb_b, ast_b, min_b in eval_batches:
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
                    min_b.get(pid, 0.0),
                )
                all_player_details.append((p_row, opp_def_row, res))
                ranked_rows.append({
                    "Player": p_row["PLAYER_NAME"],
                    "Team": f"{p_row['TEAM_ABBR']} vs {opp_def_row['TEAM_ABBR']}",
                    "Pos": f"{p_row['POSITION']} ({pos_bucket(p_row['POSITION'])})",
                    "Auto Style": res["archetype"],
                    "Line": p_line,
                    "Season Avg": res["season_avg"],
                    "Median": res["median_val"],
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
            st.subheader(f"🛡️ Overall Position Overview vs `{home_row['TEAM_ABBR']}`")
            st.dataframe(best_position_against_opp(active_away, home_row, pos_matrix_df), use_container_width=True, hide_index=True)
        with pos_c2:
            st.subheader(f"🛡️ Overall Position Overview vs `{away_row['TEAM_ABBR']}`")
            st.dataframe(best_position_against_opp(active_home, away_row, pos_matrix_df), use_container_width=True, hide_index=True)

    with tab2:
        with st.spinner("Computing league-wide positional points/rebounds/assists given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🛡️ Defense & Offense Rankings (Worst-to-Best & Best-to-Worst)")
        board_metric = st.radio(
            "Select Team Board",
            [
                "Defense: Worst-to-Best (Most Points Allowed First)",
                "Defense: Best-to-Worst (Fewest Points Allowed First)",
                "Offense: Highest-to-Lowest Scoring (Most PPG First)",
            ],
            horizontal=True,
        )

        if board_metric.startswith("Defense: Worst"):
            t_board = teams_df.sort_values("OPP_PTS", ascending=False).reset_index(drop=True)
        elif board_metric.startswith("Defense: Best"):
            t_board = teams_df.sort_values("OPP_PTS", ascending=True).reset_index(drop=True)
        else:
            t_board = teams_df.sort_values("PTS", ascending=False).reset_index(drop=True)

        t_board.insert(0, "Rank #", [f"#{i + 1}" for i in range(len(t_board))])
        t_board["Auto ESPN Tendencies"] = t_board.apply(
            lambda r: ", ".join(infer_team_tendencies_from_stats(r, pos_matrix_df)[0]) or "Balanced",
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
                "Auto ESPN Tendencies",
            ]],
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("---")
        st.subheader("🎯 Points / Rebounds / Assists / 3PM Given Up by Position (G / F / C)")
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
            rank_order = st.selectbox("Order", ["Most Given Up First (#30 Softest → #1)", "Least Given Up First (#1 Toughest → #30)"])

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
        with st.spinner("Computing league-wide positional points/rebounds/assists given up from ESPN..."):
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

            p_pts_b, p_reb_b, p_ast_b, p_min_b, _ = compute_vacancy_boosts(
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
                p_min_b.get(pid_p, 0.0),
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
            m5.metric(f"{p_stat} Avg | Median | L5", f"{detail['season_avg']} | {detail['median_val']} | {detail['l5_avg']}")

            if not p_logs.empty and p_stat in p_logs.columns:
                p_logs["Result"] = p_logs[p_stat].apply(lambda v: "✅ HIT OVER" if v > person_line else "❌ MISSED")
                base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
                extra_cols = [p_stat] if p_stat not in base_cols else []
                st.dataframe(p_logs[base_cols + extra_cols + ["Result"]], use_container_width=True, hide_index=True)


if __name__ == "__main__":
    render_app()
'''

with open("app.py", "w", encoding="utf-8") as f:
    f.write(enhanced_code)

compile(enhanced_code, "app.py", "exec")
print("Enhanced app.py compiled cleanly. Line count:", len(enhanced_code.splitlines()))