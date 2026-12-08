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
        l5_pts = round(p_logs["PTS"].mean(), 1) if
