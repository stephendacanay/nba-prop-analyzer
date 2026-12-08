import math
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


@st.cache_data(ttl=3600)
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
    df["PACE_SOFTNESS_RK"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=False, method="min").astype(int)
    return df


@st.cache_data(ttl=3600)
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


@st.cache_data(ttl=3600)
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


@st.cache_data(ttl=3600)
def build_team_player_summary(team_id: str, team_abbr: str) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Builds per-game and last-5 averages for active rotation players."""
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
        if avg_min < 10.0:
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


@st.cache_data(ttl=3600)
def build_league_position_allowed_matrix(teams_df: pd.DataFrame) -> pd.DataFrame:
    """Aggregates actual opponent box-score stats surrendered by each team by position group."""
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
            tmp = logs[["GAME_ID", "OPP_ABBR", "PTS", "REB", "AST", "FG3M", "PRA"]].copy()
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
    ]:
        pos_avgs[out_col] = (pos_avgs[col] / pos_avgs["DEF_GP"]).round(1)

    for metric in ["PTS_ALWD", "REB_ALWD", "AST_ALWD", "3PM_ALWD", "PRA_ALWD"]:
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


def compute_vacancy_boosts(team_players: pd.DataFrame, out_names: list[str]) -> tuple[dict, dict, dict, list[str]]:
    pts_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    reb_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    ast_b = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    notes = []

    if not out_names or team_players.empty:
        return pts_b, reb_b, ast_b, notes

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_names)]
    act_df = team_players[~team_players["PLAYER_NAME"].isin(out_names)]
    if out_df.empty or act_df.empty:
        return pts_b, reb_b, ast_b, notes

    for _, out_p in out_df.iterrows():
        o_pos = pos_bucket(out_p["POSITION"])
        notes.append(f"{out_p['PLAYER_NAME']} ({out_p['POSITION']}) OUT → frees {out_p['PTS']} PPG, {out_p['REB']} RPG, {out_p['AST']} APG")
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

            pts_b[aid] += out_p["PTS"] * 0.28 * w
            reb_b[aid] += out_p["REB"] * 0.28 * w
            ast_b[aid] += out_p["AST"] * 0.28 * w

    return pts_b, reb_b, ast_b, notes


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
) -> dict:
    """Computes a clear per-player likelihood (%) to beat `line` + positional ranks."""
    p_pos = pos_bucket(player_row["POSITION"])
    opp_abbr = str(def_team_row["TEAM_ABBR"]).upper()

    def_soft_rk = int(def_team_row["DEF_SOFTNESS_RK"])
    def_tough_rk = int(def_team_row["DEF_TOUGHNESS_RK"])

    pos_soft_rk = 15
    pos_alwd_val = 0.0
    if not pos_matrix_df.empty:
        m_sub = pos_matrix_df[(pos_matrix_df["OPP_ABBR"] == opp_abbr) & (pos_matrix_df["POS_GROUP"] == p_pos)]
        if not m_sub.empty:
            mr = m_sub.iloc[0]
            metric_map = {
                "PTS": ("PTS_ALWD", "PTS_ALWD_SOFT_RK"),
                "REB": ("REB_ALWD", "REB_ALWD_SOFT_RK"),
                "AST": ("AST_ALWD", "AST_ALWD_SOFT_RK"),
                "FG3M": ("3PM_ALWD", "3PM_ALWD_SOFT_RK"),
                "PRA": ("PRA_ALWD", "PRA_ALWD_SOFT_RK"),
                "PR": ("PTS_ALWD", "PTS_ALWD_SOFT_RK"),
                "PA": ("PTS_ALWD", "PTS_ALWD_SOFT_RK"),
                "RA": ("REB_ALWD", "REB_ALWD_SOFT_RK"),
            }
            val_col, rk_col = metric_map.get(stat_col, ("PTS_ALWD", "PTS_ALWD_SOFT_RK"))
            pos_alwd_val = float(mr[val_col])
            pos_soft_rk = int(mr[rk_col])

    if logs.empty or stat_col not in logs.columns:
        return {
            "season_hr_str": "0/0 (0.0%)",
            "l10_hr_str": "0/0 (0.0%)",
            "l5_hr_str": "0/0 (0.0%)",
            "l5_dots": "-----",
            "h2h_str": "0/0 (N/A)",
            "season_avg": 0.0,
            "l5_avg": 0.0,
            "proj_val": 0.0,
            "likelihood_pct": 0.0,
            "grade": "D",
            "def_soft_rk": def_soft_rk,
            "def_tough_rk": def_tough_rk,
            "pos_soft_rk": pos_soft_rk,
            "pos_alwd_val": pos_alwd_val,
            "verdict": "⚪ NO LOGS",
            "reason": "No game log data available",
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
    l5_avg = round(float(l5[stat_col].mean()), 1)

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

    proj_val = round(season_avg + boost_val, 1)
    proj_edge = (proj_val - line) / max(1.0, line)

    pos_adj = ((pos_soft_rk - 15.5) / 14.5) * 0.05
    def_adj = ((def_soft_rk - 15.5) / 14.5) * 0.03

    raw_prob = (0.38 * s_rate) + (0.28 * l10_rate) + (0.14 * h2h_rate) + (0.20 * (0.5 + proj_edge)) + pos_adj + def_adj
    likelihood_pct = round(max(3.0, min(96.0, raw_prob * 100)), 1)
    grade = format_matchup_grade(likelihood_pct)

    if likelihood_pct >= 62.0 and proj_val >= line:
        verdict = "🟢 LIKELY TO HIT"
    elif likelihood_pct <= 42.0 or proj_val < (line - 1.5):
        verdict = "🔴 UNLIKELY / FADE"
    else:
        verdict = "🟡 COIN FLIP"

    reasons = [
        f"Proj {proj_val} vs {line}",
        f"Pos #{pos_soft_rk} Soft vs {p_pos}",
        f"Def #{def_soft_rk} Soft",
    ]
    if not h2h_logs.empty:
        reasons.append(f"H2H {h2h_str}")
    if boost_val >= 0.8:
        reasons.append(f"+{boost_val:.1f} vacancy")

    return {
        "season_hr_str": f"{hits_all}/{n_all} ({s_rate * 100:.1f}%)",
        "l10_hr_str": f"{int((l10[stat_col] > line).sum())}/{len(l10)} ({l10_rate * 100:.0f}%)",
        "l5_hr_str": f"{l5_hits}/{len(l5)} ({l5_rate * 100:.0f}%)",
        "l5_dots": l5_dots,
        "h2h_str": h2h_str,
        "season_avg": season_avg,
        "l5_avg": l5_avg,
        "proj_val": proj_val,
        "likelihood_pct": likelihood_pct,
        "grade": grade,
        "def_soft_rk": def_soft_rk,
        "def_tough_rk": def_tough_rk,
        "pos_soft_rk": pos_soft_rk,
        "pos_alwd_val": pos_alwd_val,
        "verdict": verdict,
        "reason": " • ".join(reasons),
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
    st.caption("Real 2026–27 rosters & game logs • Worst-to-best defenses & positional points given up • Per-player hit likelihood.")

    with st.spinner("Loading 2026–27 NBA standings and team stats..."):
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

    with st.sidebar:
        st.header("⚙️ Matchup Setup")
        away_name = st.selectbox(
            "Away Team",
            team_names,
            index=team_names.index("Boston Celtics") if "Boston Celtics" in team_names else 0,
        )
        home_name = st.selectbox(
            "Home Team",
            team_names,
            index=team_names.index("Atlanta Hawks") if "Atlanta Hawks" in team_names else min(1, len(team_names) - 1),
        )

    if away_name == home_name:
        st.warning("Select two different teams to analyze a matchup.")
        return

    away_row = team_map[away_name]
    home_row = team_map[home_name]

    with st.spinner(f"Fetching real 2026–27 game logs for {away_name} and {home_name}..."):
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
        "🎯 Best Position vs. OPP & Player Likelihood",
        "🛡️ League Defense & Positional Points Allowed",
        "🪜 Ladder & Parlay Builder",
        "👤 Per-Person Stats & Hit Check",
    ])

    with tab1:
        with st.spinner("Computing league-wide positional points/rebounds/assists given up..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader(f"🛡️ Best Position to Bet Against Opponent (OPP): {away_name} @ {home_name}")
        st.caption("Ranks #1 to #30 from **#1 Tough** (least given up) to **#30 Soft** (most given up) using real 2026–27 game logs.")

        p_col1, p_col2 = st.columns(2)
        with p_col1:
            st.markdown(f"#### Best Positions to Bet vs. {home_name} (`{home_row['TEAM_ABBR']}` OPP)")
            st.dataframe(best_position_against_opp(active_away, home_row, pos_matrix_df), use_container_width=True, hide_index=True)
        with p_col2:
            st.markdown(f"#### Best Positions to Bet vs. {away_name} (`{away_row['TEAM_ABBR']}` OPP)")
            st.dataframe(best_position_against_opp(active_home, away_row, pos_matrix_df), use_container_width=True, hide_index=True)

        st.markdown("---")
        st.subheader("📊 All Active Players — Most Likely to Beat a Line")

        f1, f2, f3 = st.columns([2, 2, 1])
        with f1:
            board_side = st.selectbox(
                "Select Team Roster",
                [f"{away_name} (vs. {home_row['TEAM_ABBR']})", f"{home_name} (vs. {away_row['TEAM_ABBR']})"],
            )
        with f2:
            board_market_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="board_mkt")
        with f3:
            board_line = st.number_input("Test Line", min_value=0.5, max_value=75.0, value=7.5, step=0.5, key="board_line")

        board_stat = PROP_STAT_MAP[board_market_label]
        is_away_board = board_side.startswith(away_name)
        roster_to_rank = active_away if is_away_board else active_home
        opp_def_row = home_row if is_away_board else away_row
        pts_b, reb_b, ast_b, vac_notes = compute_vacancy_boosts(
            away_players if is_away_board else home_players,
            out_away if is_away_board else out_home,
        )

        for n in vac_notes:
            st.caption(f"🩺 {n}")

        ranked_rows = []
        for _, p_row in roster_to_rank.iterrows():
            pid = p_row["PLAYER_ID"]
            res = evaluate_player_line_likelihood(
                p_row,
                all_logs_map.get(pid, pd.DataFrame()),
                board_stat,
                board_line,
                opp_def_row,
                pos_matrix_df,
                pts_b.get(pid, 0.0),
                reb_b.get(pid, 0.0),
                ast_b.get(pid, 0.0),
            )
            ranked_rows.append({
                "Player": p_row["PLAYER_NAME"],
                "Pos": f"{p_row['POSITION']} ({pos_bucket(p_row['POSITION'])})",
                "Grade": res["grade"],
                "Season Avg": res["season_avg"],
                "L5 Avg (Last 5)": f"{res['l5_avg']} {res['l5_dots']}",
                "Proj vs Line": f"{res['proj_val']} vs {board_line}",
                "Season HR": res["season_hr_str"],
                "L10 HR": res["l10_hr_str"],
                f"H2H vs {opp_def_row['TEAM_ABBR']}": res["h2h_str"],
                "DEF Soft Rank": f"#{res['def_soft_rk']}",
                "POS Soft Rank": f"#{res['pos_soft_rk']}",
                "Hit Likelihood (%)": res["likelihood_pct"],
                "Likelihood Signal": res["verdict"],
                "Why": res["reason"],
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

    with tab2:
        with st.spinner("Computing league-wide positional points/rebounds/assists given up..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🛡️ Worst-to-Best Team Defenses (Points Allowed Per Game)")
        def_sort_mode = st.radio(
            "Sort Team Defenses By",
            ["Worst Defense First (Most Points Allowed — Best for Overs)", "Best Defense First (Fewest Points Allowed — Tough Matchups)"],
            horizontal=True,
        )
        asc_flag = def_sort_mode.startswith("Best")
        def_board = teams_df.sort_values("OPP_PTS", ascending=asc_flag).reset_index(drop=True)
        def_board.insert(0, "Sort #", [f"#{i + 1}" for i in range(len(def_board))])
        def_board["Defense Label"] = def_board["DEF_SOFTNESS_RK"].apply(
            lambda r: "🟢 SOFTEST (Target Overs)" if r >= 22 else ("🟡 MIDDLE" if r >= 10 else "🔴 TOUGHEST (Lockdown)")
        )
        st.dataframe(
            def_board[[
                "Sort #",
                "TEAM_NAME",
                "TEAM_ABBR",
                "GP",
                "W",
                "L",
                "OPP_PTS",
                "PTS",
                "DEF_SOFTNESS_RK",
                "DEF_TOUGHNESS_RK",
                "Defense Label",
            ]],
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("---")
        st.subheader("🎯 Worst-to-Best Points / Rebounds / Assists Given Up by Position (G / F / C)")
        st.caption("See which teams get hit hardest by **Guards (`G`)**, **Forwards (`F`)**, or **Centers (`C`)**.")

        c_sel1, c_sel2, c_sel3 = st.columns(3)
        with c_sel1:
            pos_filter = st.selectbox("Position Bucket", ["G (Guards)", "F (Forwards)", "C (Centers)"])
        with c_sel2:
            stat_alwd_choice = st.selectbox("Stat Given Up", ["Points (PTS_ALWD)", "Rebounds (REB_ALWD)", "Assists (AST_ALWD)", "3-Pointers (3PM_ALWD)"])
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
            pm_view["Pos Matchup Tag"] = pm_view[rk_col_soft].apply(
                lambda r: "🟢 SMASH POSITION" if r >= 22 else ("🟡 AVERAGE" if r >= 10 else "🔴 TOUGH POSITION")
            )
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
                    rk_col_soft,
                    rk_col_tough,
                    "Pos Matchup Tag",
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
            with l3:
                lad_base = st.number_input("Base Line", min_value=0.5, max_value=75.0, value=7.5, step=0.5, key="lad_b")

            p_info = all_active_df[all_active_df["PLAYER_NAME"] == lad_p_name].iloc[0]
            l_stat = PROP_STAT_MAP[lad_m_label]
            p_logs = all_logs_map.get(p_info["PLAYER_ID"], pd.DataFrame())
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
        with st.spinner("Computing league-wide positional points/rebounds/assists given up..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("👤 Per-Person Stats & Line Hit Check")
        if all_active_df.empty:
            st.warning("No active players available.")
        else:
            s1, s2, s3 = st.columns([2, 2, 1])
            with s1:
                person_name = st.selectbox("Pick Player", all_active_df["PLAYER_NAME"].tolist(), key="person_sel")
            with s2:
                person_mkt_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="person_mkt")
            with s3:
                person_line = st.number_input("Sportsbook Line", min_value=0.5, max_value=75.0, value=7.5, step=0.5, key="person_line")

            p_row = all_active_df[all_active_df["PLAYER_NAME"] == person_name].iloc[0]
            p_stat = PROP_STAT_MAP[person_mkt_label]
            p_logs = all_logs_map.get(p_row["PLAYER_ID"], pd.DataFrame()).copy()

            is_away_p = p_row["TEAM_ABBR"] == away_row["TEAM_ABBR"]
            opp_row_p = home_row if is_away_p else away_row
            p_pts_b, p_reb_b, p_ast_b, _ = compute_vacancy_boosts(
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
            )

            st.markdown(f"### {person_name} (`{p_row['TEAM_ABBR']}` • `{p_row['POSITION']}`) — {detail['verdict']} ({detail['likelihood_pct']}% | Grade `{detail['grade']}`)")
            st.caption(f"Matchup ranks vs `{opp_row_p['TEAM_ABBR']}`: Overall Def Softness **#{detail['def_soft_rk']}** • Positional Softness **#{detail['pos_soft_rk']}** ({detail['pos_alwd_val']} {p_stat} allowed to {pos_bucket(p_row['POSITION'])}) • Last 5: {detail['l5_dots']}")

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Beat-Line Likelihood", f"{detail['likelihood_pct']}%")
            m2.metric("Season Hit Rate", detail["season_hr_str"])
            m3.metric("Last 10 Hit Rate", detail["l10_hr_str"])
            m4.metric(f"H2H vs {opp_row_p['TEAM_ABBR']}", detail["h2h_str"])
            m5.metric(f"{p_stat} Avg (Season | L5)", f"{detail['season_avg']} | {detail['l5_avg']}")

            if not p_logs.empty and p_stat in p_logs.columns:
                p_logs["Result"] = p_logs[p_stat].apply(lambda v: "✅ HIT OVER" if v > person_line else "❌ MISSED")
                base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
                extra_cols = [p_stat] if p_stat not in base_cols else []
                st.dataframe(p_logs[base_cols + extra_cols + ["Result"]], use_container_width=True, hide_index=True)


if __name__ == "__main__":
    render_app()
