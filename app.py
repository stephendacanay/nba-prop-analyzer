import time
import math
import pandas as pd
import streamlit as st
from nba_api.stats.static import teams
from nba_api.stats.endpoints import (
    leaguegamelog,
    leaguedashteamstats,
    leaguedashplayerstats,
    commonteamroster,
)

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

SEASON_DEFAULT = "2026-27"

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
# CACHED DATA FETCHERS (NBA_API)
# ---------------------------------------------------------
@st.cache_data(ttl=3600)
def get_all_teams():
    nba_teams = teams.get_teams()
    return sorted(nba_teams, key=lambda x: x["full_name"])


@st.cache_data(ttl=3600)
def fetch_team_base_and_opp_stats(season: str):
    """Fetches team offensive, opponent (defensive), and advanced stats."""
    base_df = leaguedashteamstats.LeagueDashTeamStats(
        season=season,
        measure_type_detailed_defense="Base",
        per_mode_detailed="PerGame",
    ).get_data_frames()[0]
    time.sleep(0.5)

    opp_df = leaguedashteamstats.LeagueDashTeamStats(
        season=season,
        measure_type_detailed_defense="Opponent",
        per_mode_detailed="PerGame",
    ).get_data_frames()[0]
    time.sleep(0.5)

    adv_df = leaguedashteamstats.LeagueDashTeamStats(
        season=season,
        measure_type_detailed_defense="Advanced",
        per_mode_detailed="PerGame",
    ).get_data_frames()[0]
    time.sleep(0.5)

    misc_opp_df = leaguedashteamstats.LeagueDashTeamStats(
        season=season,
        measure_type_detailed_defense="Misc",
        per_mode_detailed="PerGame",
    ).get_data_frames()[0]

    merged = (
        base_df[["TEAM_ID", "TEAM_NAME", "GP", "W", "L", "PTS", "REB", "AST", "TOV"]]
        .merge(
            opp_df[
                [
                    "TEAM_ID",
                    "OPP_PTS",
                    "OPP_FG_PCT",
                    "OPP_FG3M",
                    "OPP_FG3_PCT",
                    "OPP_FTA",
                    "OPP_OREB",
                    "OPP_REB",
                    "OPP_AST",
                    "OPP_TOV",
                ]
            ],
            on="TEAM_ID",
        )
        .merge(
            adv_df[["TEAM_ID", "PACE", "OFF_RATING", "DEF_RATING", "DREB_PCT", "OREB_PCT"]],
            on="TEAM_ID",
        )
        .merge(
            misc_opp_df[
                ["TEAM_ID", "OPP_PTS_PAINT", "OPP_PTS_2ND_CHANCE", "OPP_PTS_FB", "OPP_PTS_OFF_TOV"]
            ],
            on="TEAM_ID",
        )
    )

    rank_cols = {
        "OPP_PTS": "RK_PTS_ALLOWED",
        "OPP_PTS_PAINT": "RK_PAINT_ALLOWED",
        "OPP_FG3_PCT": "RK_3PT_PCT_ALLOWED",
        "OPP_FTA": "RK_FTA_ALLOWED",
        "OPP_REB": "RK_REB_ALLOWED",
        "OPP_OREB": "RK_OREB_ALLOWED",
        "OPP_AST": "RK_AST_ALLOWED",
        "OPP_PTS_FB": "RK_FB_ALLOWED",
        "PACE": "RK_PACE",
    }
    for col, rk_col in rank_cols.items():
        merged[rk_col] = merged[col].rank(ascending=False, method="min").astype(int)

    return merged


@st.cache_data(ttl=3600)
def fetch_player_stats_and_logs(season: str):
    """Fetches player per-game averages and full season game logs with combo stats."""
    player_df = leaguedashplayerstats.LeagueDashPlayerStats(
        season=season,
        per_mode_detailed="PerGame",
    ).get_data_frames()[0]
    time.sleep(0.5)

    gamelog_df = leaguegamelog.LeagueGameLog(
        season=season,
        player_or_team_abbreviation="P",
        season_type_all_star="Regular Season",
    ).get_data_frames()[0]

    gamelog_df["OPP_ABBR"] = gamelog_df["MATCHUP"].apply(lambda m: m.split(" ")[-1])
    gamelog_df["PRA"] = gamelog_df["PTS"] + gamelog_df["REB"] + gamelog_df["AST"]
    gamelog_df["PR"] = gamelog_df["PTS"] + gamelog_df["REB"]
    gamelog_df["PA"] = gamelog_df["PTS"] + gamelog_df["AST"]
    gamelog_df["RA"] = gamelog_df["REB"] + gamelog_df["AST"]
    gamelog_df["GAME_DATE_DT"] = pd.to_datetime(gamelog_df["GAME_DATE"])
    gamelog_df = gamelog_df.sort_values("GAME_DATE_DT", ascending=False)

    return player_df, gamelog_df


@st.cache_data(ttl=86400)
def fetch_team_roster_positions(team_id: int, season: str):
    """Fetches official roster positions for a team."""
    roster = commonteamroster.CommonTeamRoster(team_id=team_id, season=season).get_data_frames()[0]
    return roster[["PLAYER_ID", "PLAYER", "POSITION", "HEIGHT", "WEIGHT"]]


# ---------------------------------------------------------
# ANALYTICAL HELPER FUNCTIONS
# ---------------------------------------------------------
def normalize_position(pos_str: str) -> str:
    if not isinstance(pos_str, str) or not pos_str:
        return "F"
    pos_str = pos_str.upper()
    if pos_str == "C" or pos_str.startswith("C-"):
        return "C"
    if pos_str.startswith("F"):
        return "F"
    if pos_str.startswith("G"):
        return "G"
    return "F"


def identify_team_weaknesses(team_row: pd.Series) -> list[dict]:
    checks = [
        ("Interior / Paint Defense", team_row["OPP_PTS_PAINT"], "Paint PPG", team_row["RK_PAINT_ALLOWED"], "Target slashers, post bigs & rim runners."),
        ("Overall Scoring Defense", team_row["OPP_PTS"], "OPP PPG", team_row["RK_PTS_ALLOWED"], "High-usage scorers get elevated shot volume."),
        ("3-Point Perimeter Defense", round(team_row["OPP_FG3_PCT"] * 100, 1), "OPP 3PT%", team_row["RK_3PT_PCT_ALLOWED"], "Target catch-and-shoot wings & stretch bigs."),
        ("Foul Discipline (Free Throws)", team_row["OPP_FTA"], "OPP FTA/G", team_row["RK_FTA_ALLOWED"], "Target aggressive drivers who draw contact."),
        ("Defensive Glass / Rebounding", team_row["OPP_REB"], "OPP RPG", team_row["RK_REB_ALLOWED"], "Target physical centers & rebounding wings."),
        ("Second-Chance / OREB Allowed", team_row["OPP_OREB"], "OPP OREB/G", team_row["RK_OREB_ALLOWED"], "Target high-motor offensive rebounders."),
        ("Ball Movement / Assists Allowed", team_row["OPP_AST"], "OPP APG", team_row["RK_AST_ALLOWED"], "Target primary playmakers & elbow hubs."),
        ("Transition Defense", team_row["OPP_PTS_FB"], "Fastbreak PPG", team_row["RK_FB_ALLOWED"], "Target athletic open-floor finishers."),
    ]
    weaknesses = []
    for label, val, unit, rk, tip in checks:
        if rk <= 12:
            severity = "CRITICAL WEAKNESS" if rk <= 5 else "EXPLOITABLE SOFT SPOT"
            weaknesses.append({
                "Weakness Area": label,
                "Stat Allowed": f"{val} {unit}",
                "NBA Weakness Rank": f"#{rk} Softest (of 30)",
                "Severity": severity,
                "Prop Action": tip,
            })
    return sorted(weaknesses, key=lambda x: int(x["NBA Weakness Rank"].split("#")[1].split(" ")[0]))


def compute_vacancy_boosts(
    team_players: pd.DataFrame, out_player_names: list[str]
) -> tuple[dict[int, float], dict[int, float], dict[int, float], list[str]]:
    pts_boost = {int(row["PLAYER_ID"]): 0.0 for _, row in team_players.iterrows()}
    reb_boost = {int(row["PLAYER_ID"]): 0.0 for _, row in team_players.iterrows()}
    ast_boost = {int(row["PLAYER_ID"]): 0.0 for _, row in team_players.iterrows()}
    notes = []

    if not out_player_names:
        return pts_boost, reb_boost, ast_boost, notes

    out_df = team_players[team_players["PLAYER_NAME"].isin(out_player_names)]
    active_df = team_players[~team_players["PLAYER_NAME"].isin(out_player_names)]

    if out_df.empty or active_df.empty:
        return pts_boost, reb_boost, ast_boost, notes

    for _, out_p in out_df.iterrows():
        out_pos = out_p["POS_BUCKET"]
        vacated_min = out_p["MIN"]
        vacated_pts = out_p["PTS"]
        vacated_reb = out_p["REB"]
        vacated_ast = out_p["AST"]

        notes.append(
            f"{out_p['PLAYER_NAME']} ({out_p['POSITION']}) OUT → frees {vacated_min:.1f} MIN, "
            f"{vacated_pts:.1f} PPG, {vacated_reb:.1f} RPG, {vacated_ast:.1f} APG"
        )

        same_pos = active_df[active_df["POS_BUCKET"] == out_pos]
        other_pos = active_df[active_df["POS_BUCKET"] != out_pos]

        same_min_sum = same_pos["MIN"].sum() if not same_pos.empty else 0.0
        other_min_sum = other_pos["MIN"].sum() if not other_pos.empty else 0.0

        share_factor = 0.28
        for _, act_p in active_df.iterrows():
            aid = int(act_p["PLAYER_ID"])
            if act_p["POS_BUCKET"] == out_pos and same_min_sum > 0:
                weight = 0.70 * (act_p["MIN"] / same_min_sum) + (
                    0.30 * (act_p["MIN"] / other_min_sum) if other_min_sum > 0 else 0.0
                )
            elif other_min_sum > 0:
                weight = 0.30 * (act_p["MIN"] / other_min_sum) + (
                    0.70 * (act_p["MIN"] / same_min_sum) if same_min_sum > 0 else 0.0
                )
            else:
                weight = act_p["MIN"] / active_df["MIN"].sum()

            pts_boost[aid] += vacated_pts * share_factor * weight
            reb_boost[aid] += vacated_reb * share_factor * weight
            ast_boost[aid] += vacated_ast * share_factor * weight

    return pts_boost, reb_boost, ast_boost, notes


def compute_player_prop_edges(
    off_team_id: int,
    def_team_row: pd.Series,
    player_df: pd.DataFrame,
    gamelog_df: pd.DataFrame,
    season: str,
    out_players: list[str],
) -> tuple[pd.DataFrame, list[str]]:
    roster_df = fetch_team_roster_positions(off_team_id, season)
    team_players = (
        player_df[(player_df["TEAM_ID"] == off_team_id) & (player_df["MIN"] >= 12.0)]
        .merge(roster_df[["PLAYER_ID", "POSITION"]], on="PLAYER_ID", how="left")
    )
    team_players["POSITION"] = team_players["POSITION"].fillna("F")
    team_players["POS_BUCKET"] = team_players["POSITION"].apply(normalize_position)

    pts_boost, reb_boost, ast_boost, vacancy_notes = compute_vacancy_boosts(
        team_players, out_players
    )

    active_players = team_players[~team_players["PLAYER_NAME"].isin(out_players)]
    rows = []

    for _, p in active_players.iterrows():
        pid = int(p["PLAYER_ID"])
        pos_raw = p["POSITION"]
        pos_bucket = p["POS_BUCKET"]

        p_logs = gamelog_df[gamelog_df["PLAYER_ID"] == pid].head(5)
        l5_pts = round(p_logs["PTS"].mean(), 1) if len(p_logs) > 0 else p["PTS"]
        l5_reb = round(p_logs["REB"].mean(), 1) if len(p_logs) > 0 else p["REB"]
        l5_ast = round(p_logs["AST"].mean(), 1) if len(p_logs) > 0 else p["AST"]

        proj_pts = round(p["PTS"] + pts_boost.get(pid, 0.0), 1)
        proj_reb = round(p["REB"] + reb_boost.get(pid, 0.0), 1)
        proj_ast = round(p["AST"] + ast_boost.get(pid, 0.0), 1)

        edge_score = 50
        reasons = []

        if def_team_row["RK_PAINT_ALLOWED"] <= 8 and (pos_bucket in ["C", "F"] or p["FG_PCT"] >= 0.49):
            edge_score += 14
            reasons.append(f"#{def_team_row['RK_PAINT_ALLOWED']} Paint D")

        if def_team_row["RK_3PT_PCT_ALLOWED"] <= 8 and p["FG3A"] >= 4.0:
            edge_score += 13
            reasons.append(f"#{def_team_row['RK_3PT_PCT_ALLOWED']} 3PT% D ({p['FG3A']} 3PA)")

        if def_team_row["RK_REB_ALLOWED"] <= 10 and proj_reb >= 5.5:
            edge_score += 13
            reasons.append(f"#{def_team_row['RK_REB_ALLOWED']} REB D")

        if def_team_row["RK_AST_ALLOWED"] <= 10 and proj_ast >= 4.0:
            edge_score += 12
            reasons.append(f"#{def_team_row['RK_AST_ALLOWED']} AST D")

        if def_team_row["RK_FTA_ALLOWED"] <= 8 and p["FTA"] >= 3.5:
            edge_score += 9
            reasons.append(f"#{def_team_row['RK_FTA_ALLOWED']} FTA D")

        if def_team_row["RK_PACE"] <= 8:
            edge_score += 7
            reasons.append(f"#{def_team_row['RK_PACE']} Pace")

        total_boost = pts_boost.get(pid, 0.0) + reb_boost.get(pid, 0.0) + ast_boost.get(pid, 0.0)
        if total_boost >= 1.5:
            edge_score += 8
            reasons.append(f"Vacancy boost (+{proj_pts - p['PTS']:.1f} PTS / +{proj_reb - p['REB']:.1f} REB)")

        if def_team_row["RK_PTS_ALLOWED"] >= 25 and len(reasons) == 0:
            edge_score -= 18
            reasons.append("Tough top-6 scoring defense")

        edge_score = max(15, min(99, edge_score))

        if proj_reb >= 7.5 and def_team_row["RK_REB_ALLOWED"] <= 12:
            best_prop = f"OVER Rebounds (Proj {proj_reb} | L5 {l5_reb})"
        elif proj_ast >= 5.0 and def_team_row["RK_AST_ALLOWED"] <= 12:
            best_prop = f"OVER Assists (Proj {proj_ast} | L5 {l5_ast})"
        elif edge_score >= 65:
            best_prop = f"OVER Points / PRA (Proj {proj_pts} PTS | L5 {l5_pts})"
        elif edge_score <= 42:
            best_prop = "FADE / AVOID Overs"
        else:
            best_prop = "Neutral / Alt Lines Only"

        signal = "🟢 GOOD PROP" if edge_score >= 65 else ("🔴 AVOID / UNDER" if edge_score <= 42 else "🟡 NEUTRAL")

        rows.append({
            "Player": p["PLAYER_NAME"],
            "Pos": pos_raw,
            "MIN": round(p["MIN"], 1),
            "PTS (Proj | L5)": f"{p['PTS']} ({proj_pts} | {l5_pts})",
            "REB (Proj | L5)": f"{p['REB']} ({proj_reb} | {l5_reb})",
            "AST (Proj | L5)": f"{p['AST']} ({proj_ast} | {l5_ast})",
            "Edge Score": edge_score,
            "Signal": signal,
            "Recommended Prop Angle": best_prop,
            "Matchup & Vacancy Edge": " • ".join(reasons) if reasons else "Neutral baseline matchup",
        })

    df_out = pd.DataFrame(rows)
    if not df_out.empty:
        df_out = df_out.sort_values(by=["Edge Score", "MIN"], ascending=[False, False])
    return df_out, vacancy_notes


def compute_hit_rate_metrics(logs: pd.DataFrame, stat_col: str, line: float) -> dict:
    """Computes numeric and formatted Over hit rates across Season, Last 10, and Last 5 games."""
    if logs.empty:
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
    """Converts a probability (0 to 1) into fair implied American odds."""
    if prob <= 0.01:
        return "+9900"
    if prob >= 0.99:
        return "-9900"
    if prob >= 0.5:
        odds = -round((prob / (1.0 - prob)) * 100)
        return f"{odds}"
    odds = round(((1.0 - prob) / prob) * 100)
    return f"+{odds}"


def build_ladder_table(player_name: str, stat_col: str, base_line: float, logs: pd.DataFrame) -> pd.DataFrame:
    """Generates a 4-rung alternate line ladder around the selected base line."""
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
        metrics = compute_hit_rate_metrics(logs, stat_col, line_val)
        milestone_num = math.floor(line_val) + 1
        ladder_rows.append({
            "Ladder Tier": label,
            "Target": f"{milestone_num}+ {stat_col} (Over {line_val})",
            "Line": line_val,
            "Season Hit Rate": metrics["season"],
            "Last 10 Hit Rate": metrics["l10"],
            "Last 5 Hit Rate": metrics["l5"],
            "Fair Odds (Season)": prob_to_american_odds(metrics["season_rate"]),
            "Season Rate Raw": metrics["season_rate"],
            "L10 Rate Raw": metrics["l10_rate"],
        })
    return pd.DataFrame(ladder_rows)


def compute_shared_game_parlay_rate(legs: list[dict], gamelog_df: pd.DataFrame) -> tuple[int, int]:
    """Checks how often all legs in the slip hit simultaneously on shared game dates."""
    if not legs:
        return 0, 0

    date_sets = []
    hit_date_sets = []

    for leg in legs:
        p_logs = gamelog_df[gamelog_df["PLAYER_ID"] == leg["player_id"]]
        played_dates = set(p_logs["GAME_DATE"].tolist())
        cleared_dates = set(p_logs[p_logs[leg["stat_col"]] > leg["line"]]["GAME_DATE"].tolist())
        date_sets.append(played_dates)
        hit_date_sets.append(cleared_dates)

    common_dates = set.intersection(*date_sets)
    if not common_dates:
        return 0, 0

    all_hit_dates = set.intersection(*hit_date_sets).intersection(common_dates)
    return len(all_hit_dates), len(common_dates)


# ---------------------------------------------------------
# MAIN UI LAYOUT
# ---------------------------------------------------------
st.title("🏀 NBA Pre-Game Matchup, Ladder & Parlay Analyzer")
st.caption("Pre-game defensive weakness scanner, injury vacancy model, multi-rung ladder builder, and parlay hit-rate calculator.")

all_teams = get_all_teams()
team_names = [t["full_name"] for t in all_teams]
team_map = {t["full_name"]: t for t in all_teams}

with st.spinner("Loading NBA pre-game team & player statistics..."):
    try:
        team_stats_df = fetch_team_base_and_opp_stats(SEASON_DEFAULT)
        player_stats_df, gamelog_df = fetch_player_stats_and_logs(SEASON_DEFAULT)
    except Exception as e:
        st.error(f"Could not load stats from NBA Stats API: {e}")
        st.stop()

with st.sidebar:
    st.header("⚙️ Matchup & Injury Setup")
    away_team_name = st.selectbox("Away Team", team_names, index=team_names.index("Boston Celtics"))
    home_team_name = st.selectbox("Home Team", team_names, index=team_names.index("Atlanta Hawks"))

    away_id = team_map[away_team_name]["id"]
    home_id = team_map[home_team_name]["id"]

    away_roster_names = sorted(
        player_stats_df[player_stats_df["TEAM_ID"] == away_id]["PLAYER_NAME"].unique().tolist()
    )
    home_roster_names = sorted(
        player_stats_df[player_stats_df["TEAM_ID"] == home_id]["PLAYER_NAME"].unique().tolist()
    )

    st.markdown("### 🏥 Ruled OUT Players")
    out_away = st.multiselect(f"{away_team_name} OUT", away_roster_names, default=[])
    out_home = st.multiselect(f"{home_team_name} OUT", home_roster_names, default=[])

    st.markdown("---")
    st.markdown(f"### 🎟️ Active Parlay Slip ({len(st.session_state.parlay_legs)} Legs)")
    if st.session_state.parlay_legs:
        for idx, leg in enumerate(st.session_state.parlay_legs):
            st.caption(f"{idx + 1}. {leg['player']} — Over {leg['line']} {leg['stat_col']}")
        if st.button("🗑️ Clear Parlay Slip", use_container_width=True):
            st.session_state.parlay_legs = []
            st.rerun()
    else:
        st.caption("No legs added yet. Build legs in the Parlay & Ladder tab.")

if away_team_name == home_team_name:
    st.warning("Select two different teams to compare a pre-game matchup.")
    st.stop()

away_info = team_map[away_team_name]
home_info = team_map[home_team_name]
away_row = team_stats_df[team_stats_df["TEAM_ID"] == away_id].iloc[0]
home_row = team_stats_df[team_stats_df["TEAM_ID"] == home_id].iloc[0]

# Top Metrics Bar
c1, c2, c3, c4 = st.columns(4)
c1.metric(f"{away_info['abbreviation']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
c2.metric(f"{home_info['abbreviation']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
c3.metric(f"{away_info['abbreviation']} OPP PPG / DefRtg", f"{away_row['OPP_PTS']} | {away_row['DEF_RATING']}")
c4.metric(f"{home_info['abbreviation']} OPP PPG / DefRtg", f"{home_row['OPP_PTS']} | {home_row['DEF_RATING']}")

# Active Player Pool (Matchup + All League Players Option)
matchup_active_names = sorted(
    player_stats_df[
        (player_stats_df["TEAM_ID"].isin([away_id, home_id]))
        & (~player_stats_df["PLAYER_NAME"].isin(out_away + out_home))
    ]["PLAYER_NAME"].unique().tolist()
)
all_league_active_names = sorted(
    player_stats_df[
        (player_stats_df["MIN"] >= 10.0)
        & (~player_stats_df["PLAYER_NAME"].isin(out_away + out_home))
    ]["PLAYER_NAME"].unique().tolist()
)

# ---------------------------------------------------------
# MAIN NAVIGATION TABS
# ---------------------------------------------------------
main_tab1, main_tab2, main_tab3 = st.tabs([
    "🎯 Matchup Weaknesses & Prop Edges",
    "🪜 Parlay & Ladder Builder",
    "📈 Single-Prop Hit-Rate Scanner",
])

# =========================================================
# TAB 1: MATCHUP WEAKNESSES & PROP EDGES
# =========================================================
with main_tab1:
    st.subheader(f"🛡️ Team Defensive Weaknesses: {away_team_name} @ {home_team_name}")
    w_left, w_right = st.columns(2)

    with w_left:
        st.markdown(f"#### {away_team_name} Weaknesses")
        away_weak = identify_team_weaknesses(away_row)
        if away_weak:
            st.dataframe(pd.DataFrame(away_weak), use_container_width=True, hide_index=True)
        else:
            st.info(f"No bottom-12 defensive categories found for {away_team_name}.")

    with w_right:
        st.markdown(f"#### {home_team_name} Weaknesses")
        home_weak = identify_team_weaknesses(home_row)
        if home_weak:
            st.dataframe(pd.DataFrame(home_weak), use_container_width=True, hide_index=True)
        else:
            st.info(f"No bottom-12 defensive categories found for {home_team_name}.")

    st.markdown("---")
    st.subheader("🔥 Player Prop Advantage Board")

    away_edges_df, away_vac_notes = compute_player_prop_edges(
        away_id, home_row, player_stats_df, gamelog_df, SEASON_DEFAULT, out_away
    )
    home_edges_df, home_vac_notes = compute_player_prop_edges(
        home_id, away_row, player_stats_df, gamelog_df, SEASON_DEFAULT, out_home
    )

    for note in away_vac_notes + home_vac_notes:
        st.caption(f"🩺 {note}")

    sub_t1, sub_t2 = st.tabs([
        f"{away_team_name} vs. {home_info['abbreviation']} Defense",
        f"{home_team_name} vs. {away_info['abbreviation']} Defense",
    ])

    with sub_t1:
        st.dataframe(
            away_edges_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Edge Score": st.column_config.ProgressColumn(
                    "Edge Score", min_value=0, max_value=100, format="%d"
                )
            },
        )

    with sub_t2:
        st.dataframe(
            home_edges_df,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Edge Score": st.column_config.ProgressColumn(
                    "Edge Score", min_value=0, max_value=100, format="%d"
                )
            },
        )

# =========================================================
# TAB 2: PARLAY & LADDER BUILDER
# =========================================================
with main_tab2:
    st.subheader("🪜 Multi-Rung Alternate Line Ladder Builder")
    st.caption("Generate 4-rung alternate lines (Safe Floor → Ceiling) and push any rung or custom prop directly to your Parlay Slip.")

    pool_mode = st.radio(
        "Player Pool Filter",
        ["Current Matchup Players Only", "All NBA Active Players (Multi-Game Parlay)"],
        horizontal=True,
    )
    builder_pool = (
        matchup_active_names
        if pool_mode == "Current Matchup Players Only"
        else all_league_active_names
    )

    b_col1, b_col2, b_col3 = st.columns([2, 2, 1])
    with b_col1:
        ladder_player = st.selectbox("Select Player for Ladder", builder_pool, key="ladder_player_sel")
    with b_col2:
        ladder_prop_label = st.selectbox("Select Market", list(PROP_STAT_MAP.keys()), key="ladder_market_sel")
    with b_col3:
        ladder_base_line = st.number_input(
            "Main Sportsbook Line", min_value=0.5, max_value=75.0, value=9.5, step=0.5, key="ladder_line_inp"
        )

    ladder_stat_col = PROP_STAT_MAP[ladder_prop_label]
    ladder_p_row = player_stats_df[player_stats_df["PLAYER_NAME"] == ladder_player].iloc[0]
    ladder_pid = int(ladder_p_row["PLAYER_ID"])
    ladder_logs = gamelog_df[gamelog_df["PLAYER_ID"] == ladder_pid]

    ladder_df = build_ladder_table(ladder_player, ladder_stat_col, ladder_base_line, ladder_logs)

    st.dataframe(
        ladder_df[[
            "Ladder Tier",
            "Target",
            "Season Hit Rate",
            "Last 10 Hit Rate",
            "Last 5 Hit Rate",
            "Fair Odds (Season)",
        ]],
        use_container_width=True,
        hide_index=True,
    )

    # Quick-add buttons for each ladder rung
    st.markdown("**Quick-Add Rung to Parlay Slip:**")
    btn_cols = st.columns(4)
    for i, r_row in ladder_df.iterrows():
        with btn_cols[i]:
            btn_label = f"➕ {r_row['Target']}"
            if st.button(btn_label, key=f"add_rung_{i}_{ladder_pid}_{ladder_stat_col}_{r_row['Line']}", use_container_width=True):
                st.session_state.parlay_legs.append({
                    "player": ladder_player,
                    "player_id": ladder_pid,
                    "team": ladder_p_row["TEAM_ABBREVIATION"],
                    "stat_col": ladder_stat_col,
                    "line": float(r_row["Line"]),
                    "target_label": r_row["Target"],
                    "season_rate": float(r_row["Season Rate Raw"]),
                    "l10_rate": float(r_row["L10 Rate Raw"]),
                    "season_str": r_row["Season Hit Rate"],
                    "l10_str": r_row["Last 10 Hit Rate"],
                })
                st.rerun()

    st.markdown("---")

    # ---------------------------------------------------------
    # COMBINED PARLAY SLIP & PROBABILITY CALCULATOR
    # ---------------------------------------------------------
    st.subheader("🎟️ Parlay Slip & Combined Hit-Rate Calculator")

    if not st.session_state.parlay_legs:
        st.info("Your Parlay Slip is currently empty. Click any **➕ Add Rung** button above to start building a parlay.")
    else:
        slip_df = pd.DataFrame([
            {
                "Leg #": idx + 1,
                "Player": leg["player"],
                "Team": leg["team"],
                "Selection": leg["target_label"],
                "Season Hit Rate": leg["season_str"],
                "Last 10 Hit Rate": leg["l10_str"],
                "Implied Fair Odds": prob_to_american_odds(leg["season_rate"]),
            }
            for idx, leg in enumerate(st.session_state.parlay_legs)
        ])
        st.dataframe(slip_df, use_container_width=True, hide_index=True)

        # Calculate combined metrics
        comb_season_prob = 1.0
        comb_l10_prob = 1.0
        for leg in st.session_state.parlay_legs:
            comb_season_prob *= leg["season_rate"]
            comb_l10_prob *= leg["l10_rate"]

        co_hits, co_games = compute_shared_game_parlay_rate(st.session_state.parlay_legs, gamelog_df)
        co_pct = (co_hits / co_games * 100) if co_games > 0 else 0.0

        p_m1, p_m2, p_m3, p_m4 = st.columns(4)
        p_m1.metric("Total Legs", f"{len(st.session_state.parlay_legs)} Legs")
        p_m2.metric("Combined Hit Rate (Season)", f"{comb_season_prob * 100:.1f}%")
        p_m3.metric("Combined Hit Rate (Last 10)", f"{comb_l10_prob * 100:.1f}%")
        p_m4.metric("Fair Parlay Odds (Season)", prob_to_american_odds(comb_season_prob))

        if co_games > 0:
            st.caption(
                f"📅 **Historical Same-Day Co-Occurrence:** All {len(st.session_state.parlay_legs)} legs cleared on the "
                f"same game date in **{co_hits}/{co_games} ({co_pct:.1f}%)** shared slates this season."
            )

        rem_col1, rem_col2 = st.columns([3, 1])
        with rem_col1:
            leg_labels = [
                f"Leg {i + 1}: {l['player']} — {l['target_label']}"
                for i, l in enumerate(st.session_state.parlay_legs)
            ]
            leg_to_remove = st.selectbox("Select Leg to Remove", leg_labels, key="rem_leg_sel")
        with rem_col2:
            st.markdown("<br>", unsafe_allow_html=True)
            if st.button("❌ Remove Leg", use_container_width=True):
                rem_idx = leg_labels.index(leg_to_remove)
                st.session_state.parlay_legs.pop(rem_idx)
                st.rerun()

# =========================================================
# TAB 3: SINGLE-PROP HIT-RATE SCANNER
# =========================================================
with main_tab3:
    st.subheader("📈 Single-Prop Line & Game-Log Hit-Rate Scanner")

    calc_col1, calc_col2, calc_col3 = st.columns([2, 2, 1])
    with calc_col1:
        selected_player = st.selectbox("Select Active Player", matchup_active_names, key="single_player_sel")
    with calc_col2:
        selected_prop_label = st.selectbox("Select Prop Market", list(PROP_STAT_MAP.keys()), key="single_market_sel")
    with calc_col3:
        prop_line = st.number_input("Sportsbook Line", min_value=0.5, max_value=75.0, value=9.5, step=0.5, key="single_line_inp")

    stat_col = PROP_STAT_MAP[selected_prop_label]
    player_id_val = int(
        player_stats_df[player_stats_df["PLAYER_NAME"] == selected_player].iloc[0]["PLAYER_ID"]
    )
    p_logs_full = gamelog_df[gamelog_df["PLAYER_ID"] == player_id_val].copy()

    hit_stats = compute_hit_rate_metrics(p_logs_full, stat_col, prop_line)

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"Season Over {prop_line}", hit_stats["season"])
    m2.metric(f"Last 10 Over {prop_line}", hit_stats["l10"])
    m3.metric(f"Last 5 Over {prop_line}", hit_stats["l5"])
    m4.metric(f"{stat_col} Avg (Season | L5)", f"{hit_stats['avg_all']} | {hit_stats['avg_l5']}")

   if not p_logs_full.empty:
        p_logs_full["Hit Over"] = p_logs_full[stat_col].apply(lambda v: "✅ OVER" if v > prop_line else "❌ UNDER")
        base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
        extra_cols = [stat_col] if stat_col not in base_cols else []
        display_cols = base_cols + extra_cols + ["Hit Over"]
        st.dataframe(
            p_logs_full[display_cols].head(15),
            use_container_width=True,
            hide_index=True,
        )
