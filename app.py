import math
import time
import pandas as pd
import streamlit as st
from nba_api.stats.endpoints import (
    commonteamroster,
    leaguegamelog,
    leaguedashplayerstats,
    leaguedashteamstats,
)
from nba_api.stats.static import teams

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

NBA_HEADERS = {
    "Host": "stats.nba.com",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nba.com/",
    "Origin": "https://www.nba.com",
    "Connection": "keep-alive",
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
# FALLBACK SAMPLE DATA (WHEN STATS.NBA.COM TIMES OUT)
# ---------------------------------------------------------
def build_fallback_datasets():
    """Provides realistic 2026-27 matchup data if stats.nba.com blocks cloud requests."""
    team_rows = [
        {
            "TEAM_ID": 1610612738,
            "TEAM_NAME": "Boston Celtics",
            "GP": 23,
            "W": 15,
            "L": 8,
            "PTS": 113.4,
            "REB": 44.8,
            "AST": 25.6,
            "TOV": 14.2,
            "OPP_PTS": 103.0,
            "OPP_FG_PCT": 0.431,
            "OPP_FG3M": 11.2,
            "OPP_FG3_PCT": 0.318,
            "OPP_FTA": 18.4,
            "OPP_OREB": 12.6,
            "OPP_REB": 45.2,
            "OPP_AST": 23.1,
            "OPP_TOV": 13.8,
            "PACE": 98.4,
            "OFF_RATING": 114.8,
            "DEF_RATING": 105.2,
            "DREB_PCT": 0.682,
            "OREB_PCT": 0.285,
            "OPP_PTS_PAINT": 38.1,
            "OPP_PTS_2ND_CHANCE": 15.0,
            "OPP_PTS_FB": 14.0,
            "OPP_PTS_OFF_TOV": 17.5,
        },
        {
            "TEAM_ID": 1610612737,
            "TEAM_NAME": "Atlanta Hawks",
            "GP": 22,
            "W": 14,
            "L": 8,
            "PTS": 115.2,
            "REB": 45.9,
            "AST": 27.4,
            "TOV": 14.5,
            "OPP_PTS": 111.6,
            "OPP_FG_PCT": 0.454,
            "OPP_FG3M": 13.4,
            "OPP_FG3_PCT": 0.362,
            "OPP_FTA": 22.1,
            "OPP_OREB": 11.8,
            "OPP_REB": 44.6,
            "OPP_AST": 26.8,
            "OPP_TOV": 15.4,
            "PACE": 102.6,
            "OFF_RATING": 112.1,
            "DEF_RATING": 108.7,
            "DREB_PCT": 0.715,
            "OREB_PCT": 0.318,
            "OPP_PTS_PAINT": 49.4,
            "OPP_PTS_2ND_CHANCE": 14.2,
            "OPP_PTS_FB": 15.8,
            "OPP_PTS_OFF_TOV": 16.9,
        },
        {
            "TEAM_ID": 1610612759,
            "TEAM_NAME": "San Antonio Spurs",
            "GP": 24,
            "W": 19,
            "L": 5,
            "PTS": 116.8,
            "REB": 46.5,
            "AST": 26.9,
            "TOV": 13.1,
            "OPP_PTS": 106.4,
            "OPP_FG_PCT": 0.436,
            "OPP_FG3M": 13.6,
            "OPP_FG3_PCT": 0.366,
            "OPP_FTA": 16.7,
            "OPP_OREB": 11.2,
            "OPP_REB": 43.1,
            "OPP_AST": 24.0,
            "OPP_TOV": 12.9,
            "PACE": 99.6,
            "OFF_RATING": 115.7,
            "DEF_RATING": 105.3,
            "DREB_PCT": 0.742,
            "OREB_PCT": 0.290,
            "OPP_PTS_PAINT": 41.2,
            "OPP_PTS_2ND_CHANCE": 12.8,
            "OPP_PTS_FB": 12.5,
            "OPP_PTS_OFF_TOV": 15.1,
        },
        {
            "TEAM_ID": 1610612763,
            "TEAM_NAME": "Memphis Grizzlies",
            "GP": 24,
            "W": 16,
            "L": 8,
            "PTS": 114.5,
            "REB": 45.1,
            "AST": 26.2,
            "TOV": 13.7,
            "OPP_PTS": 109.8,
            "OPP_FG_PCT": 0.448,
            "OPP_FG3M": 12.9,
            "OPP_FG3_PCT": 0.354,
            "OPP_FTA": 20.5,
            "OPP_OREB": 12.1,
            "OPP_REB": 44.0,
            "OPP_AST": 25.1,
            "OPP_TOV": 14.3,
            "PACE": 100.8,
            "OFF_RATING": 113.4,
            "DEF_RATING": 108.9,
            "DREB_PCT": 0.720,
            "OREB_PCT": 0.298,
            "OPP_PTS_PAINT": 46.8,
            "OPP_PTS_2ND_CHANCE": 13.9,
            "OPP_PTS_FB": 14.4,
            "OPP_PTS_OFF_TOV": 16.2,
        },
    ]
    team_df = pd.DataFrame(team_rows)

    player_rows = [
        {"PLAYER_ID": 1628369, "PLAYER_NAME": "Jayson Tatum", "TEAM_ID": 1610612738, "TEAM_ABBREVIATION": "BOS", "POSITION": "F", "MIN": 35.4, "PTS": 26.0, "REB": 7.1, "AST": 6.9, "FG_PCT": 0.468, "FG3A": 8.4, "FTA": 7.2},
        {"PLAYER_ID": 202331, "PLAYER_NAME": "Paul George", "TEAM_ID": 1610612738, "TEAM_ABBREVIATION": "BOS", "POSITION": "F", "MIN": 32.1, "PTS": 19.2, "REB": 6.4, "AST": 4.3, "FG_PCT": 0.452, "FG3A": 7.1, "FTA": 4.4},
        {"PLAYER_ID": 1627759, "PLAYER_NAME": "Jaylen Brown", "TEAM_ID": 1610612738, "TEAM_ABBREVIATION": "BOS", "POSITION": "G-F", "MIN": 33.8, "PTS": 23.4, "REB": 5.8, "AST": 4.6, "FG_PCT": 0.479, "FG3A": 5.8, "FTA": 5.9},
        {"PLAYER_ID": 1628401, "PLAYER_NAME": "Derrick White", "TEAM_ID": 1610612738, "TEAM_ABBREVIATION": "BOS", "POSITION": "G", "MIN": 31.6, "PTS": 15.8, "REB": 4.4, "AST": 5.2, "FG_PCT": 0.445, "FG3A": 7.5, "FTA": 2.6},
        {"PLAYER_ID": 1631166, "PLAYER_NAME": "Neemias Queta", "TEAM_ID": 1610612738, "TEAM_ABBREVIATION": "BOS", "POSITION": "C", "MIN": 23.5, "PTS": 10.6, "REB": 7.3, "AST": 1.9, "FG_PCT": 0.612, "FG3A": 0.1, "FTA": 2.8},
        {"PLAYER_ID": 1630552, "PLAYER_NAME": "Jalen Johnson", "TEAM_ID": 1610612737, "TEAM_ABBREVIATION": "ATL", "POSITION": "F", "MIN": 35.8, "PTS": 20.8, "REB": 9.4, "AST": 6.5, "FG_PCT": 0.504, "FG3A": 3.6, "FTA": 5.1},
        {"PLAYER_ID": 1630700, "PLAYER_NAME": "Dyson Daniels", "TEAM_ID": 1610612737, "TEAM_ABBREVIATION": "ATL", "POSITION": "G", "MIN": 33.2, "PTS": 13.4, "REB": 6.2, "AST": 5.4, "FG_PCT": 0.471, "FG3A": 2.8, "FTA": 2.5},
        {"PLAYER_ID": 1630164, "PLAYER_NAME": "Nickeil Alexander-Walker", "TEAM_ID": 1610612737, "TEAM_ABBREVIATION": "ATL", "POSITION": "G", "MIN": 30.4, "PTS": 16.5, "REB": 3.8, "AST": 3.6, "FG_PCT": 0.442, "FG3A": 6.2, "FTA": 2.9},
        {"PLAYER_ID": 1630168, "PLAYER_NAME": "Onyeka Okongwu", "TEAM_ID": 1610612737, "TEAM_ABBREVIATION": "ATL", "POSITION": "C", "MIN": 27.6, "PTS": 12.9, "REB": 8.6, "AST": 2.4, "FG_PCT": 0.585, "FG3A": 1.4, "FTA": 3.6},
        {"PLAYER_ID": 1641705, "PLAYER_NAME": "Victor Wembanyama", "TEAM_ID": 1610612759, "TEAM_ABBREVIATION": "SAS", "POSITION": "C-F", "MIN": 33.9, "PTS": 24.8, "REB": 11.2, "AST": 4.1, "FG_PCT": 0.486, "FG3A": 6.8, "FTA": 6.4},
        {"PLAYER_ID": 1642264, "PLAYER_NAME": "Stephon Castle", "TEAM_ID": 1610612759, "TEAM_ABBREVIATION": "SAS", "POSITION": "G", "MIN": 31.2, "PTS": 16.2, "REB": 4.9, "AST": 5.7, "FG_PCT": 0.461, "FG3A": 3.2, "FTA": 4.2},
        {"PLAYER_ID": 1629660, "PLAYER_NAME": "Ty Jerome", "TEAM_ID": 1610612763, "TEAM_ABBREVIATION": "MEM", "POSITION": "G", "MIN": 31.8, "PTS": 21.9, "REB": 3.4, "AST": 4.8, "FG_PCT": 0.489, "FG3A": 6.4, "FTA": 4.5},
        {"PLAYER_ID": 1642346, "PLAYER_NAME": "Zach Edey", "TEAM_ID": 1610612763, "TEAM_ABBREVIATION": "MEM", "POSITION": "C", "MIN": 26.4, "PTS": 11.4, "REB": 9.1, "AST": 1.6, "FG_PCT": 0.578, "FG3A": 0.6, "FTA": 3.3},
    ]
    player_df = pd.DataFrame(player_rows)

    log_rows = []
    dates = pd.date_range(end=pd.Timestamp("2026-12-08"), periods=12, freq="2D")
    for p in player_rows:
        for idx, dt in enumerate(reversed(dates)):
            delta = (idx % 3 - 1) * 2
            pts = max(4, round(p["PTS"] + delta))
            reb = max(1, round(p["REB"] + ((idx % 2) - 0.5) * 2))
            ast = max(1, round(p["AST"] + ((idx % 3) - 1)))
            fg3m = max(0, round(p["FG3A"] * 0.36 + ((idx % 2) - 0.5)))
            log_rows.append({
                "PLAYER_ID": p["PLAYER_ID"],
                "PLAYER_NAME": p["PLAYER_NAME"],
                "GAME_DATE": dt.strftime("%b %d, %Y"),
                "GAME_DATE_DT": dt,
                "MATCHUP": f"{p['TEAM_ABBREVIATION']} vs. OPP",
                "OPP_ABBR": "OPP",
                "MIN": p["MIN"],
                "PTS": pts,
                "REB": reb,
                "AST": ast,
                "FG3M": fg3m,
                "PRA": pts + reb + ast,
                "PR": pts + reb,
                "PA": pts + ast,
                "RA": reb + ast,
            })
    gamelog_df = pd.DataFrame(log_rows).sort_values("GAME_DATE_DT", ascending=False)
    return team_df, player_df, gamelog_df


def call_endpoint_with_retry(endpoint_cls, kwargs: dict, retries: int = 2, base_sleep: float = 1.2):
    """Retries NBA Stats API calls with custom headers and timeout before raising."""
    last_err = None
    for attempt in range(retries):
        try:
            return endpoint_cls(headers=NBA_HEADERS, timeout=60, **kwargs).get_data_frames()[0]
        except Exception as err:
            last_err = err
            time.sleep(base_sleep * (attempt + 1))
    raise last_err


# ---------------------------------------------------------
# CACHED DATA FETCHERS (NBA_API + RESILIENT FALLBACK)
# ---------------------------------------------------------
@st.cache_data(ttl=3600)
def get_all_teams():
    nba_teams = teams.get_teams()
    return sorted(nba_teams, key=lambda x: x["full_name"])


@st.cache_data(ttl=3600)
def load_all_nba_data(season: str):
    """Loads live NBA Stats data if reachable; falls back cleanly if stats.nba.com times out."""
    try:
        base_df = call_endpoint_with_retry(
            leaguedashteamstats.LeagueDashTeamStats,
            {"season": season, "measure_type_detailed_defense": "Base", "per_mode_detailed": "PerGame"},
        )
        time.sleep(1.0)

        opp_df = call_endpoint_with_retry(
            leaguedashteamstats.LeagueDashTeamStats,
            {"season": season, "measure_type_detailed_defense": "Opponent", "per_mode_detailed": "PerGame"},
        )
        time.sleep(1.0)

        adv_df = call_endpoint_with_retry(
            leaguedashteamstats.LeagueDashTeamStats,
            {"season": season, "measure_type_detailed_defense": "Advanced", "per_mode_detailed": "PerGame"},
        )
        time.sleep(1.0)

        misc_opp_df = call_endpoint_with_retry(
            leaguedashteamstats.LeagueDashTeamStats,
            {"season": season, "measure_type_detailed_defense": "Misc", "per_mode_detailed": "PerGame"},
        )
        time.sleep(1.0)

        player_df = call_endpoint_with_retry(
            leaguedashplayerstats.LeagueDashPlayerStats,
            {"season": season, "per_mode_detailed": "PerGame"},
        )
        time.sleep(1.0)

        gamelog_df = call_endpoint_with_retry(
            leaguegamelog.LeagueGameLog,
            {"season": season, "player_or_team_abbreviation": "P", "season_type_all_star": "Regular Season"},
        )

        team_df = (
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

        gamelog_df["OPP_ABBR"] = gamelog_df["MATCHUP"].apply(lambda m: m.split(" ")[-1])
        gamelog_df["PRA"] = gamelog_df["PTS"] + gamelog_df["REB"] + gamelog_df["AST"]
        gamelog_df["PR"] = gamelog_df["PTS"] + gamelog_df["REB"]
        gamelog_df["PA"] = gamelog_df["PTS"] + gamelog_df["AST"]
        gamelog_df["RA"] = gamelog_df["REB"] + gamelog_df["AST"]
        gamelog_df["GAME_DATE_DT"] = pd.to_datetime(gamelog_df["GAME_DATE"])
        gamelog_df = gamelog_df.sort_values("GAME_DATE_DT", ascending=False)

        return team_df, player_df, gamelog_df, True, ""

    except Exception as e:
        fb_team, fb_player, fb_logs = build_fallback_datasets()
        return fb_team, fb_player, fb_logs, False, str(e)


@st.cache_data(ttl=86400)
def fetch_team_roster_positions(team_id: int, season: str, player_df: pd.DataFrame, is_live: bool):
    """Fetches official roster positions, falling back to player table positions if needed."""
    if is_live:
        try:
            roster = commonteamroster.CommonTeamRoster(
                team_id=team_id, season=season, headers=NBA_HEADERS, timeout=45
            ).get_data_frames()[0]
            return roster[["PLAYER_ID", "PLAYER", "POSITION", "HEIGHT", "WEIGHT"]]
        except Exception:
            pass

    sub = player_df[player_df["TEAM_ID"] == team_id].copy()
    if "POSITION" not in sub.columns:
        sub["POSITION"] = "F"
    return sub[["PLAYER_ID", "PLAYER_NAME", "POSITION"]].rename(columns={"PLAYER_NAME": "PLAYER"})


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


def add_weakness_ranks(team_df: pd.DataFrame) -> pd.DataFrame:
    df = team_df.copy()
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
    total_teams = max(1, len(df))
    for col, rk_col in rank_cols.items():
        if col in df.columns:
            raw_rk = df[col].rank(ascending=False, method="min")
            # Scale rank cleanly if subset fallback is active
            if total_teams < 30:
                df[rk_col] = (((raw_rk - 1) / max(1, total_teams - 1)) * 29 + 1).round().astype(int)
            else:
                df[rk_col] = raw_rk.astype(int)
    return df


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
    is_live: bool,
) -> tuple[pd.DataFrame, list[str]]:
    roster_df = fetch_team_roster_positions(off_team_id, season, player_df, is_live)
    pos_col = "POSITION" if "POSITION" in roster_df.columns else None
    team_players = player_df[(player_df["TEAM_ID"] == off_team_id) & (player_df["MIN"] >= 12.0)].copy()

    if pos_col:
        team_players = team_players.merge(roster_df[["PLAYER_ID", "POSITION"]].drop_duplicates("PLAYER_ID"), on="PLAYER_ID", how="left")
    if "POSITION" not in team_players.columns:
        team_players["POSITION"] = "F"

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
    team_stats_raw, player_stats_df, gamelog_df, is_live, api_err = load_all_nba_data(SEASON_DEFAULT)
    team_stats_df = add_weakness_ranks(team_stats_raw)

if not is_live:
    st.warning(
        "NBA Stats API (`stats.nba.com`) timed out from Streamlit Cloud's server. "
        "Running in **Fallback Matchup Mode** (Celtics, Hawks, Spurs, Grizzlies) so you can still test all tabs and ladders."
    )
    if st.button("🔄 Retry Live NBA Stats API"):
        st.cache_data.clear()
        st.rerun()

available_team_names = [t for t in team_names if t in set(team_stats_df["TEAM_NAME"].tolist())]
if not available_team_names:
    available_team_names = team_names

default_away = "Boston Celtics" if "Boston Celtics" in available_team_names else available_team_names[0]
default_home = "Atlanta Hawks" if "Atlanta Hawks" in available_team_names else available_team_names[min(1, len(available_team_names) - 1)]

with st.sidebar:
    st.header("⚙️ Matchup & Injury Setup")
    away_team_name = st.selectbox("Away Team", available_team_names, index=available_team_names.index(default_away))
    home_team_name = st.selectbox("Home Team", available_team_names, index=available_team_names.index(default_home))

    away_id = int(team_map[away_team_name]["id"])
    home_id = int(team_map[home_team_name]["id"])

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

c1, c2, c3, c4 = st.columns(4)
c1.metric(f"{away_info['abbreviation']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
c2.metric(f"{home_info['abbreviation']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
c3.metric(f"{away_info['abbreviation']} OPP PPG / DefRtg", f"{away_row['OPP_PTS']} | {away_row['DEF_RATING']}")
c4.metric(f"{home_info['abbreviation']} OPP PPG / DefRtg", f"{home_row['OPP_PTS']} | {home_row['DEF_RATING']}")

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
        away_id, home_row, player_stats_df, gamelog_df, SEASON_DEFAULT, out_away, is_live
    )
    home_edges_df, home_vac_notes = compute_player_prop_edges(
        home_id, away_row, player_stats_df, gamelog_df, SEASON_DEFAULT, out_home, is_live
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
    st.caption("Generate 4-rung alternate lines (Safe Floor → Ceiling) and push any rung directly to your Parlay Slip.")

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