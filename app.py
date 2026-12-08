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


# ---------------------------------------------------------
# ESPN LIVE DATA FETCHERS (CLOUD-SAFE, NO API KEY)
# ---------------------------------------------------------
@st.cache_data(ttl=3600)
def fetch_espn_teams_and_standings() -> pd.DataFrame:
    """Fetches all 30 NBA teams with real 2026-27 PPG, OPP PPG, and records from ESPN."""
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
            stat_dict = {}
            for s in entry.get("stats", []):
                stat_dict[s["name"]] = s.get("value", 0.0)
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
        diff = round(float(st_data.get("differential", ppg - opp_ppg)), 1)

        rows.append({
            "TEAM_ID": tid,
            "TEAM_NAME": t["displayName"],
            "TEAM_ABBR": t["abbreviation"],
            "GP": gp,
            "W": wins,
            "L": losses,
            "PTS": ppg,
            "OPP_PTS": opp_ppg,
            "NET_DIFF": diff,
        })

    df = pd.DataFrame(rows).sort_values("TEAM_NAME").reset_index(drop=True)
    df["RK_OPP_PTS"] = df["OPP_PTS"].rank(ascending=False, method="min").astype(int)
    df["RK_PACE_EST"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=False, method="min").astype(int)
    return df


@st.cache_data(ttl=3600)
def fetch_team_roster_and_avgs(team_id: str) -> pd.DataFrame:
    """Fetches current active roster and 2026-27 per-game averages for a team."""
    url = f"{ESPN_BASE}/teams/{team_id}/roster"
    resp = requests.get(url, headers=HEADERS, timeout=20).json()
    athletes = resp.get("athletes", [])

    rows = []
    for ath in athletes:
        aid = str(ath["id"])
        name = ath.get("fullName", "Unknown")
        pos = ath.get("position", {}).get("abbreviation", "F")
        injuries = ath.get("injuries", [])
        inj_status = injuries[0].get("status", "") if injuries else ""

        rows.append({
            "PLAYER_ID": aid,
            "PLAYER_NAME": name,
            "POSITION": pos,
            "INJURY_STATUS": inj_status,
        })

    return pd.DataFrame(rows)


@st.cache_data(ttl=3600)
def fetch_player_gamelog(player_id: str) -> pd.DataFrame:
    """Fetches real 2026-27 game-by-game box scores for an individual player from ESPN."""
    url = f"{ESPN_WEB_BASE}/athletes/{player_id}/gamelog"
    resp = requests.get(url, headers=HEADERS, timeout=20).json()

    labels = resp.get("labels", [])
    events_meta = resp.get("events", {})
    season_types = resp.get("seasonTypes", [])

    log_rows = []
    for st_block in season_types:
        # Regular season entries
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
                game_date_raw = ev_info.get("gameDate", "")[:10]
                opp_abbr = ev_info.get("opponent", {}).get("abbreviation", "OPP")
                at_vs = ev_info.get("atVs", "vs")
                matchup_str = f"{at_vs} {opp_abbr}"

                def parse_num(val_str):
                    try:
                        return float(str(val_str).split("-")[0])
                    except Exception:
                        return 0.0

                minutes = parse_num(stat_map.get("MIN", 0))
                pts = parse_num(stat_map.get("PTS", 0))
                reb = parse_num(stat_map.get("REB", 0))
                ast = parse_num(stat_map.get("AST", 0))
                stl = parse_num(stat_map.get("STL", 0))
                blk = parse_num(stat_map.get("BLK", 0))
                fg3m = parse_num(stat_map.get("3PT", "0-0"))

                log_rows.append({
                    "GAME_ID": ev_id,
                    "GAME_DATE": game_date_raw,
                    "MATCHUP": matchup_str,
                    "OPP_ABBR": opp_abbr,
                    "MIN": int(round(minutes)),
                    "PTS": int(round(pts)),
                    "REB": int(round(reb)),
                    "AST": int(round(ast)),
                    "STL": int(round(stl)),
                    "BLK": int(round(blk)),
                    "FG3M": int(round(fg3m)),
                    "PRA": int(round(pts + reb + ast)),
                    "PR": int(round(pts + reb)),
                    "PA": int(round(pts + ast)),
                    "RA": int(round(reb + ast)),
                })

    if not log_rows:
        return pd.DataFrame()

    df = pd.DataFrame(log_rows).drop_duplicates(subset=["GAME_ID"])
    df = df.sort_values("GAME_DATE", ascending=False).reset_index(drop=True)
    return df


@st.cache_data(ttl=3600)
def build_team_player_summary(team_id: str, team_abbr: str) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Builds season averages & recent L5 averages for all active players on a team."""
    roster_df = fetch_team_roster_and_avgs(team_id)
    summary_rows = []
    logs_by_player = {}

    for _, r in roster_df.iterrows():
        pid = r["PLAYER_ID"]
        logs = fetch_player_gamelog(pid)
        logs_by_player[pid] = logs

        if logs.empty:
            continue

        gp = len(logs)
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
            "GP": gp,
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


# ---------------------------------------------------------
# ANALYTICAL HELPER FUNCTIONS
# ---------------------------------------------------------
def normalize_position(pos_str: str) -> str:
    p = str(pos_str).upper()
    if "C" in p and "G" not in p:
        return "C"
    if "F" in p:
        return "F"
    return "G"


def compute_team_defensive_profile(team_row: pd.Series, team_logs_dict: dict[str, pd.DataFrame]) -> list[dict]:
    """Evaluates team defensive softness from real opponent scoring and pace metrics."""
    insights = []
    rk_opp = int(team_row["RK_OPP_PTS"])
    rk_pace = int(team_row["RK_PACE_EST"])

    if rk_opp <= 12:
        insights.append({
            "Category": "Scoring Defense (OPP PPG)",
            "Value": f"{team_row['OPP_PTS']} OPP PPG",
            "NBA Softness Rank": f"#{rk_opp} Most Points Allowed (of 30)",
            "Action": "Target primary scorers and high-usage ball handlers.",
        })
    else:
        insights.append({
            "Category": "Scoring Defense (OPP PPG)",
            "Value": f"{team_row['OPP_PTS']} OPP PPG",
            "NBA Softness Rank": f"#{rk_opp} Most Points Allowed (Top-{31 - rk_opp} Defense)",
            "Action": "Tougher scoring environment; favor rebounds/assists or alt floors.",
        })

    if rk_pace <= 10:
        insights.append({
            "Category": "Game Tempo / Possessions",
            "Value": f"{round(team_row['PTS'] + team_row['OPP_PTS'], 1)} Combined PPG",
            "NBA Softness Rank": f"#{rk_pace} Highest-Scoring Environment (of 30)",
            "Action": "Extra possessions boost PRA, rebounds, and 3PT attempts.",
        })

    return insights


def compute_vacancy_boosts(
    team_players: pd.DataFrame, out_player_names: list[str]
) -> tuple[dict[str, float], dict[str, float], dict[str, float], list[str]]:
    pts_boost = {row["PLAYER_ID"]: 0.0 for _, row in team_players.iterrows()}
    reb_boost = {row["PLAYER_ID"]: 0.0 for _, row in team_players.iterrows()}
    ast_boost = {row["PLAYER_ID"]: 0.0 for _, row in team_players.iterrows()}
    notes = []

    if not out_player_names:
        return pts_boost, reb_boost, ast_boost, notes

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_player_names)]
    active_df = team_players[~team_players["PLAYER_NAME"].isin(out_player_names)]

    if out_df.empty or active_df.empty:
        return pts_boost, reb_boost, ast_boost, notes

    for _, out_p in out_df.iterrows():
        out_pos = normalize_position(out_p["POSITION"])
        notes.append(
            f"{out_p['PLAYER_NAME']} ({out_p['POSITION']}) OUT → frees {out_p['MIN']} MIN, "
            f"{out_p['PTS']} PPG, {out_p['REB']} RPG, {out_p['AST']} APG"
        )

        same_pos = active_df[active_df["POSITION"].apply(normalize_position) == out_pos]
        other_pos = active_df[active_df["POSITION"].apply(normalize_position) != out_pos]
        same_min = same_pos["MIN"].sum() if not same_pos.empty else 0.0
        other_min = other_pos["MIN"].sum() if not other_pos.empty else 0.0

        for _, act_p in active_df.iterrows():
            aid = act_p["PLAYER_ID"]
            act_pos = normalize_position(act_p["POSITION"])
            if act_pos == out_pos and same_min > 0:
                w = 0.70 * (act_p["MIN"] / same_min) + (0.30 * (act_p["MIN"] / other_min) if other_min > 0 else 0.0)
            elif other_min > 0:
                w = 0.30 * (act_p["MIN"] / other_min) + (0.70 * (act_p["MIN"] / same_min) if same_min > 0 else 0.0)
            else:
                w = act_p["MIN"] / active_df["MIN"].sum()

            pts_boost[aid] += out_p["PTS"] * 0.28 * w
            reb_boost[aid] += out_p["REB"] * 0.28 * w
            ast_boost[aid] += out_p["AST"] * 0.28 * w

    return pts_boost, reb_boost, ast_boost, notes


def build_edge_board(
    team_players: pd.DataFrame, def_team_row: pd.Series, out_players: list[str]
) -> tuple[pd.DataFrame, list[str]]:
    pts_b, reb_b, ast_b, vac_notes = compute_vacancy_boosts(team_players, out_players)
    active = team_players[~team_players["PLAYER_NAME"].isin(out_players)]
    rows = []

    rk_opp = int(def_team_row["RK_OPP_PTS"])
    rk_pace = int(def_team_row["RK_PACE_EST"])

    for _, p in active.iterrows():
        pid = p["PLAYER_ID"]
        proj_pts = round(p["PTS"] + pts_b.get(pid, 0.0), 1)
        proj_reb = round(p["REB"] + reb_b.get(pid, 0.0), 1)
        proj_ast = round(p["AST"] + ast_b.get(pid, 0.0), 1)

        score = 50
        reasons = []

        if rk_opp <= 10:
            score += 15
            reasons.append(f"#{rk_opp} softest scoring D ({def_team_row['OPP_PTS']} OPP PPG)")
        elif rk_opp >= 24:
            score -= 12
            reasons.append(f"Top-{31 - rk_opp} scoring defense")

        if rk_pace <= 10:
            score += 10
            reasons.append(f"#{rk_pace} high-pace game")

        if p["L5_PTS"] > p["PTS"] + 1.5:
            score += 8
            reasons.append(f"Hot L5 scoring ({p['L5_PTS']} PPG)")
        if p["L5_REB"] > p["REB"] + 1.0:
            score += 8
            reasons.append(f"Hot L5 glass ({p['L5_REB']} RPG)")

        if (pts_b.get(pid, 0.0) + reb_b.get(pid, 0.0)) >= 1.5:
            score += 10
            reasons.append(f"Injury vacancy boost (+{proj_pts - p['PTS']:.1f} PTS / +{proj_reb - p['REB']:.1f} REB)")

        score = max(15, min(98, score))

        if proj_reb >= 7.5:
            angle = f"OVER Rebounds (Proj {proj_reb} | L5 {p['L5_REB']})"
        elif proj_ast >= 5.0:
            angle = f"OVER Assists (Proj {proj_ast} | L5 {p['L5_AST']})"
        elif score >= 62:
            angle = f"OVER Points / PRA (Proj {proj_pts} PTS | L5 {p['L5_PTS']})"
        elif score <= 42:
            angle = "FADE / Alt Unders"
        else:
            angle = "Neutral / Alt Floor Only"

        signal = "🟢 GOOD PROP" if score >= 62 else ("🔴 TOUGH MATCHUP" if score <= 42 else "🟡 NEUTRAL")

        rows.append({
            "Player": p["PLAYER_NAME"],
            "Pos": p["POSITION"],
            "GP": p["GP"],
            "MIN": p["MIN"],
            "PTS (Proj | L5)": f"{p['PTS']} ({proj_pts} | {p['L5_PTS']})",
            "REB (Proj | L5)": f"{p['REB']} ({proj_reb} | {p['L5_REB']})",
            "AST (Proj | L5)": f"{p['AST']} ({proj_ast} | {p['L5_AST']})",
            "Edge Score": score,
            "Signal": signal,
            "Best Prop Angle": angle,
            "Matchup Notes": " • ".join(reasons) if reasons else "Standard baseline matchup",
        })

    df_out = pd.DataFrame(rows)
    if not df_out.empty:
        df_out = df_out.sort_values(by=["Edge Score", "MIN"], ascending=[False, False])
    return df_out, vac_notes


def compute_hit_rate_metrics(logs: pd.DataFrame, stat_col: str, line: float) -> dict:
    if logs.empty or stat_col not in logs.columns:
        return {
            "season_rate": 0.0,
            "l10_rate": 0.0,
            "l5_rate": 0.0,
            "season": "0/0 (0.0%)",
            "l10": "0/0 (0.0%)",
            "l5": "0/0 (0.0%)",
            "avg_all": 0.0,
            "avg_l5": 0.0,
        }

    def calc_split(sub_df: pd.DataFrame) -> tuple[float, str]:
        n = len(sub_df)
        if n == 0:
            return 0.0, "0/0 (0.0%)"
        hits = int((sub_df[stat_col] > line).sum())
        rate = hits / n
        return rate, f"{hits}/{n} ({rate * 100:.1f}%)"

    s_rate, s_str = calc_split(logs)
    l10_rate, l10_str = calc_split(logs.head(10))
    l5_rate, l5_str = calc_split(logs.head(5))

    return {
        "season_rate": s_rate,
        "l10_rate": l10_rate,
        "l5_rate": l5_rate,
        "season": s_str,
        "l10": l10_str,
        "l5": l5_str,
        "avg_all": round(logs[stat_col].mean(), 1),
        "avg_l5": round(logs.head(5)[stat_col].mean(), 1),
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

    ladder_rows = []
    for label, line_val in rungs:
        m = compute_hit_rate_metrics(logs, stat_col, line_val)
        milestone = math.floor(line_val) + 1
        ladder_rows.append({
            "Ladder Tier": label,
            "Target": f"{milestone}+ {stat_col} (Over {line_val})",
            "Line": line_val,
            "Season Hit Rate": m["season"],
            "Last 10 Hit Rate": m["l10"],
            "Last 5 Hit Rate": m["l5"],
            "Fair Odds (Season)": prob_to_american_odds(m["season_rate"]),
            "Season Rate Raw": m["season_rate"],
            "L10 Rate Raw": m["l10_rate"],
        })
    return pd.DataFrame(ladder_rows)


# ---------------------------------------------------------
# MAIN UI
# ---------------------------------------------------------
st.title("🏀 NBA Pre-Game Matchup, Ladder & Parlay Analyzer")
st.caption("Live 2026–27 rosters, real box-score game logs, defensive weakness scanner, and ladder/parlay hit-rate builder.")

with st.spinner("Loading live 2026–27 NBA teams and standings..."):
    try:
        teams_df = fetch_espn_teams_and_standings()
    except Exception as e:
        st.error(f"Could not connect to ESPN NBA API: {e}")
        st.stop()

team_names = teams_df["TEAM_NAME"].tolist()
team_map = {row["TEAM_NAME"]: row for _, row in teams_df.iterrows()}

with st.sidebar:
    st.header("⚙️ Matchup Setup")
    away_team_name = st.selectbox(
        "Away Team",
        team_names,
        index=team_names.index("Boston Celtics") if "Boston Celtics" in team_names else 0,
    )
    home_team_name = st.selectbox(
        "Home Team",
        team_names,
        index=team_names.index("Atlanta Hawks") if "Atlanta Hawks" in team_names else 1,
    )

if away_team_name == home_team_name:
    st.warning("Please select two different teams.")
    st.stop()

away_row = team_map[away_team_name]
home_row = team_map[home_team_name]

with st.spinner(f"Fetching real 2026–27 rosters & game logs for {away_team_name} and {home_team_name}..."):
    away_players_df, away_logs_map = build_team_player_summary(away_row["TEAM_ID"], away_row["TEAM_ABBR"])
    home_players_df, home_logs_map = build_team_player_summary(home_row["TEAM_ID"], home_row["TEAM_ABBR"])

all_logs_map = {**away_logs_map, **home_logs_map}

# Auto-detect ESPN-listed OUT players as default selection
default_out_away = away_players_df[away_players_df["INJURY"].str.upper() == "OUT"]["PLAYER_NAME"].tolist() if not away_players_df.empty else []
default_out_home = home_players_df[home_players_df["INJURY"].str.upper() == "OUT"]["PLAYER_NAME"].tolist() if not home_players_df.empty else []

with st.sidebar:
    st.markdown("### 🏥 Ruled OUT Players")
    out_away = st.multiselect(
        f"{away_team_name} OUT",
        away_players_df["PLAYER_NAME"].tolist() if not away_players_df.empty else [],
        default=default_out_away,
    )
    out_home = st.multiselect(
        f"{home_team_name} OUT",
        home_players_df["PLAYER_NAME"].tolist() if not home_players_df.empty else [],
        default=default_out_home,
    )

    st.markdown("---")
    st.markdown(f"### 🎟️ Active Parlay Slip ({len(st.session_state.parlay_legs)} Legs)")
    if st.session_state.parlay_legs:
        for idx, leg in enumerate(st.session_state.parlay_legs):
            st.caption(f"{idx + 1}. {leg['player']} — Over {leg['line']} {leg['stat_col']}")
        if st.button("🗑️ Clear Parlay Slip", use_container_width=True):
            st.session_state.parlay_legs = []
            st.rerun()
    else:
        st.caption("No legs added yet.")

# Top Team Snapshot
c1, c2, c3, c4 = st.columns(4)
c1.metric(f"{away_row['TEAM_ABBR']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
c2.metric(f"{home_row['TEAM_ABBR']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
c3.metric(f"{away_row['TEAM_ABBR']} OPP PPG (Rank)", f"{away_row['OPP_PTS']} (#{away_row['RK_OPP_PTS']} Softest)")
c4.metric(f"{home_row['TEAM_ABBR']} OPP PPG (Rank)", f"{home_row['OPP_PTS']} (#{home_row['RK_OPP_PTS']} Softest)")

combined_active_df = pd.concat([
    away_players_df[~away_players_df["PLAYER_NAME"].isin(out_away)],
    home_players_df[~home_players_df["PLAYER_NAME"].isin(out_home)],
], ignore_index=True)

active_player_names = combined_active_df["PLAYER_NAME"].tolist() if not combined_active_df.empty else []

# ---------------------------------------------------------
# TABS
# ---------------------------------------------------------
tab1, tab2, tab3 = st.tabs([
    "🎯 Matchup Weaknesses & Prop Edges",
    "🪜 Parlay & Ladder Builder",
    "📈 Single-Prop & Game-Log Scanner",
])

with tab1:
    st.subheader(f"🛡️ Team Defensive Profile: {away_team_name} @ {home_team_name}")
    d_col1, d_col2 = st.columns(2)
    with d_col1:
        st.markdown(f"#### {away_team_name}")
        st.dataframe(pd.DataFrame(compute_team_defensive_profile(away_row, away_logs_map)), use_container_width=True, hide_index=True)
    with d_col2:
        st.markdown(f"#### {home_team_name}")
        st.dataframe(pd.DataFrame(compute_team_defensive_profile(home_row, home_logs_map)), use_container_width=True, hide_index=True)

    st.markdown("---")
    st.subheader("🔥 Player Prop Advantage Board (Real 2026–27 Season Logs)")

    away_board, away_notes = build_edge_board(away_players_df, home_row, out_away)
    home_board, home_notes = build_edge_board(home_players_df, away_row, out_home)

    for n in away_notes + home_notes:
        st.caption(f"🩺 {n}")

    sub1, sub2 = st.tabs([
        f"{away_team_name} vs. {home_row['TEAM_ABBR']}",
        f"{home_team_name} vs. {away_row['TEAM_ABBR']}",
    ])
    with sub1:
        st.dataframe(
            away_board,
            use_container_width=True,
            hide_index=True,
            column_config={"Edge Score": st.column_config.ProgressColumn("Edge Score", min_value=0, max_value=100, format="%d")},
        )
    with sub2:
        st.dataframe(
            home_board,
            use_container_width=True,
            hide_index=True,
            column_config={"Edge Score": st.column_config.ProgressColumn("Edge Score", min_value=0, max_value=100, format="%d")},
        )

with tab2:
    st.subheader("🪜 Multi-Rung Alternate Line Ladder Builder")
    if not active_player_names:
        st.warning("No active players available for the selected teams.")
    else:
        b1, b2, b3 = st.columns([2, 2, 1])
        with b1:
            lad_player = st.selectbox("Select Active Player", active_player_names, key="lad_player")
        with b2:
            lad_market = st.selectbox("Select Market", list(PROP_STAT_MAP.keys()), key="lad_market")
        with b3:
            lad_line = st.number_input("Sportsbook Line", min_value=0.5, max_value=75.0, value=6.5, step=0.5, key="lad_line")

        p_meta = combined_active_df[combined_active_df["PLAYER_NAME"] == lad_player].iloc[0]
        p_id = p_meta["PLAYER_ID"]
        stat_col = PROP_STAT_MAP[lad_market]
        p_logs = all_logs_map.get(p_id, pd.DataFrame())

        lad_df = build_ladder_table(stat_col, lad_line, p_logs)
        st.dataframe(
            lad_df[["Ladder Tier", "Target", "Season Hit Rate", "Last 10 Hit Rate", "Last 5 Hit Rate", "Fair Odds (Season)"]],
            use_container_width=True,
            hide_index=True,
        )

        st.markdown("**Quick-Add Rung to Parlay Slip:**")
        b_cols = st.columns(4)
        for i, r_row in lad_df.iterrows():
            with b_cols[i]:
                if st.button(f"➕ {r_row['Target']}", key=f"add_{i}_{p_id}_{stat_col}_{r_row['Line']}", use_container_width=True):
                    st.session_state.parlay_legs.append({
                        "player": lad_player,
                        "player_id": p_id,
                        "team": p_meta["TEAM_ABBR"],
                        "stat_col": stat_col,
                        "line": float(r_row["Line"]),
                        "target_label": r_row["Target"],
                        "season_rate": float(r_row["Season Rate Raw"]),
                        "l10_rate": float(r_row["L10 Rate Raw"]),
                        "season_str": r_row["Season Hit Rate"],
                        "l10_str": r_row["Last 10 Hit Rate"],
                    })
                    st.rerun()

    st.markdown("---")
    st.subheader("🎟️ Combined Parlay Hit-Rate Calculator")

    if not st.session_state.parlay_legs:
        st.info("Click **➕** on any ladder rung above to build a parlay slip.")
    else:
        slip_df = pd.DataFrame([
            {
                "Leg #": idx + 1,
                "Player": leg["player"],
                "Team": leg["team"],
                "Selection": leg["target_label"],
                "Season Hit Rate": leg["season_str"],
                "Last 10 Hit Rate": leg["l10_str"],
                "Fair Odds (Season)": prob_to_american_odds(leg["season_rate"]),
            }
            for idx, leg in enumerate(st.session_state.parlay_legs)
        ])
        st.dataframe(slip_df, use_container_width=True, hide_index=True)

        comb_s = 1.0
        comb_l10 = 1.0
        for leg in st.session_state.parlay_legs:
            comb_s *= leg["season_rate"]
            comb_l10 *= leg["l10_rate"]

        pm1, pm2, pm3, pm4 = st.columns(4)
        pm1.metric("Legs", f"{len(st.session_state.parlay_legs)}")
        pm2.metric("Combined Rate (Season)", f"{comb_s * 100:.1f}%")
        pm3.metric("Combined Rate (Last 10)", f"{comb_l10 * 100:.1f}%")
        pm4.metric("Implied Parlay Odds", prob_to_american_odds(comb_s))

with tab3:
    st.subheader("📈 Single-Prop Line & Real Game-Log Scanner")
    if not active_player_names:
        st.warning("No active players available.")
    else:
        s1, s2, s3 = st.columns([2, 2, 1])
        with s1:
            sel_player = st.selectbox("Select Active Player", active_player_names, key="s_player")
        with s2:
            sel_market = st.selectbox("Select Prop Market", list(PROP_STAT_MAP.keys()), key="s_market")
        with s3:
            sel_line = st.number_input("Sportsbook Line", min_value=0.5, max_value=75.0, value=6.5, step=0.5, key="s_line")

        p_meta = combined_active_df[combined_active_df["PLAYER_NAME"] == sel_player].iloc[0]
        stat_col = PROP_STAT_MAP[sel_market]
        p_logs = all_logs_map.get(p_meta["PLAYER_ID"], pd.DataFrame()).copy()

        metrics = compute_hit_rate_metrics(p_logs, stat_col, sel_line)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric(f"Season Over {sel_line}", metrics["season"])
        m2.metric(f"Last 10 Over {sel_line}", metrics["l10"])
        m3.metric(f"Last 5 Over {sel_line}", metrics["l5"])
        m4.metric(f"{stat_col} Avg (Season | L5)", f"{metrics['avg_all']} | {metrics['avg_l5']}")

        if not p_logs.empty:
            p_logs["Hit Over"] = p_logs[stat_col].apply(lambda v: "✅ OVER" if v > sel_line else "❌ UNDER")
            base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
            extra_cols = [stat_col] if stat_col not in base_cols else []
            display_cols = base_cols + extra_cols + ["Hit Over"]
            st.dataframe(p_logs[display_cols], use_container_width=True, hide_index=True)