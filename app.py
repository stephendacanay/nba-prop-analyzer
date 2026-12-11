card_board_code = '''import math
import requests
import pandas as pd
import streamlit as st

# ---------------------------------------------------------
# PAGE CONFIG & SESSION STATE INIT
# ---------------------------------------------------------
st.set_page_config(
    page_title="NBA Matchup Prop Board (Grade, Last 5 & Def Ranks)",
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
    "3-Pointers Made (FG3M)": "FG3M",
    "Pts + Reb + Ast (PRA)": "PRA",
    "Pts + Reb (PR)": "PR",
    "Pts + Ast (PA)": "PA",
    "Reb + Ast (RA)": "RA",
}

LADDER_STEP_MAP = {
    "PTS": 2.0,
    "REB": 1.0,
    "AST": 1.0,
    "FG3M": 1.0,
    "PRA": 3.0,
    "PR": 2.0,
    "PA": 2.0,
    "RA": 2.0,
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
    return max(0.5, math.floor(avg_val) + 0.5)


def score_to_grade(score: float) -> str:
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
    if score >= 16:
        return "D"
    if score >= 9:
        return "D-"
    return "F"


def rank_badge_style(soft_rank: int) -> tuple[str, str, str]:
    """
    Returns (bg_color, text_color, tier_label) for a #1..#30 rank where:
    #1 = TOUGHEST (red), #15-#16 = MID (amber/yellow), #30 = SOFTEST (green),
    matching the visual scale in your reference images.
    """
    if soft_rank >= 23:
        return "#166534", "#dcfce7", "SOFT"
    if soft_rank >= 17:
        return "#15803d", "#f0fdf4", "FAVORABLE"
    if soft_rank >= 10:
        return "#a16207", "#fef9c3", "NEUTRAL"
    if soft_rank >= 5:
        return "#c2410c", "#ffedd5", "TOUGH"
    return "#991b1b", "#fee2e2", "BRUTAL"


def grade_badge_style(grade: str) -> tuple[str, str]:
    if grade.startswith("A"):
        return "#15803d", "#ffffff"
    if grade.startswith("B"):
        return "#1d4ed8", "#ffffff"
    if grade.startswith("C"):
        return "#a16207", "#ffffff"
    if grade.startswith("D"):
        return "#c2410c", "#ffffff"
    return "#991b1b", "#ffffff"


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
        ppg = round(float(st_data.get("avgPointsFor", 112.0)), 1)
        opp_ppg = round(float(st_data.get("avgPointsAgainst", 112.0)), 1)

        rows.append({
            "TEAM_ID": tid,
            "TEAM_NAME": t["displayName"],
            "TEAM_ABBR": t["abbreviation"],
            "W": wins,
            "L": losses,
            "PTS": ppg,
            "OPP_PTS": opp_ppg,
        })

    df = pd.DataFrame(rows).sort_values("TEAM_NAME").reset_index(drop=True)
    # #1 = Toughest (lowest OPP_PTS), #30 = Softest (highest OPP_PTS)
    df["DEF_RANK_1TO30"] = df["OPP_PTS"].rank(ascending=True, method="min").astype(int)
    # #1 = Slowest pace (lowest combined PPG), #30 = Fastest pace (highest combined PPG)
    df["PACE_RANK_1TO30"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=True, method="min").astype(int)
    return df


@st.cache_data(ttl=900)
def fetch_team_roster(team_id: str) -> pd.DataFrame:
    """Fetches current active roster and injury status for a team."""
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
    """Fetches real 2026-27 regular-season game logs for a player."""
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
    """Builds rotation summary for all active players on a team."""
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
        })

    df_sum = pd.DataFrame(summary_rows)
    if not df_sum.empty:
        df_sum = df_sum.sort_values("MIN", ascending=False).reset_index(drop=True)
    return df_sum, logs_by_player


@st.cache_data(ttl=900)
def build_league_position_allowed_matrix(teams_df: pd.DataFrame) -> pd.DataFrame:
    """
    Aggregates actual stats allowed by each opponent team by position group (G / F / C).
    RANK_1TO30: #1 = Toughest (lowest allowed), #30 = Softest (highest allowed).
    """
    all_logs = []
    for _, t_row in teams_df.iterrows():
        tid = t_row["TEAM_ID"]
        roster = fetch_team_roster(tid)
        if roster.empty:
            continue
        pos_map = {str(r["PLAYER_ID"]): pos_bucket(r["POSITION"]) for _, r in roster.iterrows()}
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
    games_per_def = combined.groupby("OPP_ABBR")["GAME_ID"].nunique().reset_index(name="DEF_GP")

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
        # #1 = Toughest (least allowed), #30 = Softest (most allowed)
        pos_avgs[f"{out_col}_TOUGH_RK"] = (
            pos_avgs.groupby("POS_GROUP")[out_col].rank(ascending=True, method="min").astype(int)
        )
        pos_avgs[f"{out_col}_SOFT_RK"] = (
            pos_avgs.groupby("POS_GROUP")[out_col].rank(ascending=False, method="min").astype(int)
        )

    return pos_avgs.merge(
        teams_df[["TEAM_ABBR", "TEAM_NAME", "OPP_PTS", "DEF_RANK_1TO30", "PACE_RANK_1TO30"]],
        left_on="OPP_ABBR",
        right_on="TEAM_ABBR",
        how="inner",
    )


def compute_vacancy_boost(team_players: pd.DataFrame, out_names: list[str], stat_col: str) -> dict[str, float]:
    boosts = {r["PLAYER_ID"]: 0.0 for _, r in team_players.iterrows()}
    if not out_names or team_players.empty:
        return boosts

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_names)]
    act_df = team_players[~team_players["PLAYER_NAME"].isin(out_names)]
    if out_df.empty or act_df.empty:
        return boosts

    def stat_val(row):
        if stat_col in ("PTS", "REB", "AST", "FG3M", "PRA"):
            return float(row[stat_col])
        if stat_col == "PR":
            return float(row["PTS"]) + float(row["REB"])
        if stat_col == "PA":
            return float(row["PTS"]) + float(row["AST"])
        if stat_col == "RA":
            return float(row["REB"]) + float(row["AST"])
        return float(row["PTS"])

    for _, out_p in out_df.iterrows():
        o_pos = pos_bucket(out_p["POSITION"])
        o_stat = stat_val(out_p)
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
            boosts[aid] += o_stat * 0.28 * w

    return boosts


def evaluate_prop_card(
    player_row: pd.Series,
    team_abbr: str,
    opp_row: pd.Series,
    logs: pd.DataFrame,
    stat_col: str,
    line: float,
    pos_matrix_df: pd.DataFrame,
    vac_boost: float = 0.0,
) -> dict:
    """
    Evaluates a single player prop using purely statistical 2026-27 ESPN data:
    - Season & Last 5 hit rate and averages
    - Opponent DEF rank (#1 Tough .. #30 Soft)
    - Opponent POS rank for that stat (#1 Tough .. #30 Soft)
    - Opponent PACE / 3rd matchup stat rank (#1 Slow/Low .. #30 Fast/High)
    """
    pg = pos_bucket(player_row["POSITION"])
    opp_abbr = str(opp_row["TEAM_ABBR"]).upper()

    def_rk = int(opp_row.get("DEF_RANK_1TO30", 15))
    pace_rk = int(opp_row.get("PACE_RANK_1TO30", 15))
    pos_rk = 15
    pos_alwd = 0.0
    pos_3pm_rk = 15

    if not pos_matrix_df.empty:
        val_col, _, tough_col = POS_ALLOWED_COL_MAP.get(
            stat_col, ("PTS_ALWD", "PTS_ALWD_SOFT_RK", "PTS_ALWD_TOUGH_RK")
        )
        m_sub = pos_matrix_df[(pos_matrix_df["OPP_ABBR"] == opp_abbr) & (pos_matrix_df["POS_GROUP"] == pg)]
        if not m_sub.empty:
            mr = m_sub.iloc[0]
            pos_alwd = float(mr[val_col])
            pos_rk = int(mr[tough_col])
            pos_3pm_rk = int(mr["3PM_ALWD_TOUGH_RK"])

    # 3rd stat column in card: 3PM rank for PTS/FG3M, DEF rank for REB/AST/combos
    third_rk = pos_3pm_rk if stat_col in ("PTS", "FG3M") else pace_rk
    third_label = "3PM POS" if stat_col in ("PTS", "FG3M") else "OPP PACE"

    if logs.empty or stat_col not in logs.columns:
        return {
            "player": player_row["PLAYER_NAME"],
            "pos": pg,
            "team": team_abbr,
            "opp": opp_abbr,
            "line": line,
            "grade": "D",
            "score": 20.0,
            "l5_dots": "-----",
            "l5_hits": 0,
            "l5_avg": 0.0,
            "season_avg": 0.0,
            "proj": 0.0,
            "def_rk": def_rk,
            "pos_rk": pos_rk,
            "third_rk": third_rk,
            "third_label": third_label,
            "pos_alwd": pos_alwd,
        }

    n_all = len(logs)
    s_rate = int((logs[stat_col] > line).sum()) / n_all
    l5 = logs.head(5)
    l5_hits = int((l5[stat_col] > line).sum())
    l5_rate = l5_hits / max(1, len(l5))
    l5_dots = "".join(["🟢" if v > line else "🔴" for v in l5[stat_col].tolist()])

    season_avg = round(float(logs[stat_col].mean()), 1)
    l5_avg = round(float(l5[stat_col].mean()), 1)
    proj = round((0.55 * season_avg) + (0.45 * l5_avg) + vac_boost, 1)

    edge_norm = max(0.0, min(1.0, 0.5 + ((proj - line) / max(1.5, line * 0.25))))
    # Higher rank (#30 = softest) increases Over score
    def_soft_norm = (def_rk - 1.0) / 29.0
    pos_soft_norm = (pos_rk - 1.0) / 29.0
    third_soft_norm = (third_rk - 1.0) / 29.0

    score = (
        (0.28 * s_rate)
        + (0.27 * l5_rate)
        + (0.20 * edge_norm)
        + (0.10 * pos_soft_norm)
        + (0.08 * def_soft_norm)
        + (0.07 * third_soft_norm)
    ) * 100.0

    grade = score_to_grade(score)
    return {
        "player": player_row["PLAYER_NAME"],
        "pos": pg,
        "team": team_abbr,
        "opp": opp_abbr,
        "line": line,
        "grade": grade,
        "score": round(score, 1),
        "l5_dots": l5_dots,
        "l5_hits": l5_hits,
        "l5_avg": l5_avg,
        "season_avg": season_avg,
        "proj": proj,
        "def_rk": def_rk,
        "pos_rk": pos_rk,
        "third_rk": third_rk,
        "third_label": third_label,
        "pos_alwd": pos_alwd,
    }


def render_rank_pill(rank_val: int) -> str:
    bg, fg, _ = rank_badge_style(rank_val)
    return (
        f"<span style='background:{bg};color:{fg};font-weight:700;"
        f"padding:4px 8px;border-radius:6px;display:inline-block;min-width:44px;text-align:center;'>"
        f"#{rank_val}</span>"
    )


def render_grade_pill(grade: str) -> str:
    bg, fg = grade_badge_style(grade)
    return (
        f"<span style='background:{bg};color:{fg};font-weight:800;"
        f"padding:5px 10px;border-radius:6px;display:inline-block;min-width:40px;text-align:center;'>"
        f"{grade}</span>"
    )


def render_matchup_card_row(item: dict, stat_col: str):
    c_player, c_grade, c_line, c_l5, c_r1, c_r2, c_r3 = st.columns([2.6, 1.0, 1.5, 2.3, 1.0, 1.0, 1.0])
    with c_player:
        st.markdown(f"**{item['player']}** `{item['pos']}`  \n<span style='color:#9ca3af;font-size:0.85em;'>{item['team']} vs {item['opp']}</span>", unsafe_allow_html=True)
    with c_grade:
        st.markdown(render_grade_pill(item["grade"]), unsafe_allow_html=True)
    with c_line:
        st.markdown(f"**{item['line']}** {stat_col}  \n<span style='color:#9ca3af;font-size:0.82em;'>Avg {item['season_avg']} • Proj {item['proj']}</span>", unsafe_allow_html=True)
    with c_l5:
        st.markdown(f"{item['l5_dots']} **{item['l5_hits']}/5**  \n<span style='color:#9ca3af;font-size:0.82em;'>avg {item['l5_avg']}</span>", unsafe_allow_html=True)
    with c_r1:
        st.markdown(render_rank_pill(item["def_rk"]), unsafe_allow_html=True)
    with c_r2:
        st.markdown(render_rank_pill(item["pos_rk"]), unsafe_allow_html=True)
    with c_r3:
        st.markdown(render_rank_pill(item["third_rk"]), unsafe_allow_html=True)


def render_app():
    st.title("🏀 NBA Matchup Props Board")
    st.caption("Pick a team to see Best & Worst player props against their opponent — graded with colors from ESPN stats (#1 Tough → #30 Soft).")

    with st.spinner("Loading 2026–27 NBA teams from ESPN..."):
        try:
            teams_df = fetch_espn_teams_and_standings()
        except Exception as e:
            st.error(f"Could not load NBA data from ESPN: {e}")
            return

    if teams_df.empty:
        st.error("No NBA teams returned from ESPN.")
        return

    team_names = teams_df["TEAM_NAME"].tolist()
    team_by_name = {r["TEAM_NAME"]: r for _, r in teams_df.iterrows()}
    team_by_abbr = {str(r["TEAM_ABBR"]).upper(): r for _, r in teams_df.iterrows()}

    default_team_idx = team_names.index("Atlanta Hawks") if "Atlanta Hawks" in team_names else 0

    c1, c2, c3, c4 = st.columns([2.2, 2.2, 2.0, 1.2])
    with c1:
        selected_team_name = st.selectbox("Select Team", team_names, index=default_team_idx)
    selected_team_row = team_by_name[selected_team_name]
    selected_abbr = str(selected_team_row["TEAM_ABBR"]).upper()

    with st.spinner(f"Loading {selected_team_name} game logs..."):
        team_players, logs_map = build_team_player_summary(selected_team_row["TEAM_ID"], selected_abbr)

    # Detect last/next opponent from recent game log if available, or let user choose
    default_opp_idx = 1 if len(team_names) > 1 else 0
    if not team_players.empty:
        first_pid = team_players.iloc[0]["PLAYER_ID"]
        first_logs = logs_map.get(first_pid, pd.DataFrame())
        if not first_logs.empty and "OPP_ABBR" in first_logs.columns:
            last_opp_abbr = str(first_logs.iloc[0]["OPP_ABBR"]).upper()
            if last_opp_abbr in team_by_abbr:
                opp_full_name = team_by_abbr[last_opp_abbr]["TEAM_NAME"]
                if opp_full_name in team_names:
                    default_opp_idx = team_names.index(opp_full_name)

    with c2:
        opp_team_name = st.selectbox("Opponent Team", team_names, index=default_opp_idx)
    with c3:
        prop_label = st.selectbox("Prop Stat", list(PROP_STAT_MAP.keys()), index=0)
    with c4:
        top_n = st.selectbox("Show Top", [5, 8, 12], index=0)

    if selected_team_name == opp_team_name:
        st.warning("Select a different opponent team.")
        return

    opp_row = team_by_name[opp_team_name]
    stat_col = PROP_STAT_MAP[prop_label]

    out_default = (
        team_players[team_players["INJURY"].astype(str).str.upper() == "OUT"]["PLAYER_NAME"].tolist()
        if not team_players.empty and "INJURY" in team_players.columns
        else []
    )
    out_players = st.multiselect(
        f"Ruled OUT on {selected_team_name} (optional)",
        team_players["PLAYER_NAME"].tolist() if not team_players.empty else [],
        default=out_default,
    )

    active_players = (
        team_players[~team_players["PLAYER_NAME"].isin(out_players)].copy()
        if not team_players.empty
        else pd.DataFrame()
    )
    vac_boosts = compute_vacancy_boost(team_players, out_players, stat_col)

    with st.spinner("Computing opponent defense & position ranks from ESPN..."):
        pos_matrix_df = build_league_position_allowed_matrix(teams_df)

    cards = []
    for _, p_row in active_players.iterrows():
        pid = p_row["PLAYER_ID"]
        p_logs = logs_map.get(pid, pd.DataFrame())
        line_val = smart_player_line(p_logs, stat_col)
        cards.append(
            evaluate_prop_card(
                p_row,
                selected_abbr,
                opp_row,
                p_logs,
                stat_col,
                line_val,
                pos_matrix_df,
                vac_boost=vac_boosts.get(pid, 0.0),
            )
        )

    cards_sorted = sorted(cards, key=lambda x: x["score"], reverse=True)
    best_cards = cards_sorted[:top_n]
    worst_cards = list(reversed(cards_sorted[-top_n:])) if len(cards_sorted) > 0 else []

    third_col_hdr = "3PM POS" if stat_col in ("PTS", "FG3M") else "OPP PACE"
    st.markdown(
        "<div style='display:flex;justify-content:space-between;align-items:center;font-size:0.85em;color:#9ca3af;margin-bottom:8px;'>"
        "<span>Rank scale: <b style='color:#ef4444;'>#1 TOUGH</b> → <b style='color:#eab308;'>#15 MID</b> → <b style='color:#22c55e;'>#30 SOFT</b></span>"
        f"<span>Matchup: <b>{selected_abbr}</b> vs <b>{opp_row['TEAM_ABBR']}</b> • {prop_label}</span>"
        "</div>",
        unsafe_allow_html=True,
    )

    st.markdown("### 🟢 BEST MATCHUPS")
    h1, h2, h3, h4, h5, h6, h7 = st.columns([2.6, 1.0, 1.5, 2.3, 1.0, 1.0, 1.0])
    h1.caption("PLAYER")
    h2.caption("GRADE")
    h3.caption("LINE")
    h4.caption("LAST 5")
    h5.caption("DEF")
    h6.caption("POS")
    h7.caption(third_col_hdr)

    for item in best_cards:
        render_matchup_card_row(item, stat_col)
        st.divider()

    st.markdown("### 🔴 WORST MATCHUPS")
    w1, w2, w3, w4, w5, w6, w7 = st.columns([2.6, 1.0, 1.5, 2.3, 1.0, 1.0, 1.0])
    w1.caption("PLAYER")
    w2.caption("GRADE")
    w3.caption("LINE")
    w4.caption("LAST 5")
    w5.caption("DEF")
    w6.caption("POS")
    w7.caption(third_col_hdr)

    for item in worst_cards:
        render_matchup_card_row(item, stat_col)
        st.divider()


if __name__ == "__main__":
    render_app()
'''

with open("app.py", "w", encoding="utf-8") as f:
    f.write(card_board_code)

compile(card_board_code, "app.py", "exec")
print("Clean card-style app.py compiled successfully. Lines:", len(card_board_code.splitlines()))