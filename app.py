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
# ESPN LIVE DATA FETCHERS (NO FAKE FALLBACK DATA)
# ---------------------------------------------------------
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
    df["RK_OPP_PTS"] = df["OPP_PTS"].rank(ascending=False, method="min").astype(int)
    df["RK_PACE_EST"] = (df["PTS"] + df["OPP_PTS"]).rank(ascending=False, method="min").astype(int)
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


# ---------------------------------------------------------
# POSITION & PROP LIKELIHOOD ANALYTICS
# ---------------------------------------------------------
def pos_bucket(pos_str: str) -> str:
    p = str(pos_str).upper()
    if "C" in p and "G" not in p:
        return "C"
    if "F" in p:
        return "F"
    return "G"


def best_position_against_opp(opp_players_df: pd.DataFrame, opp_row: pd.Series) -> pd.DataFrame:
    """
    Ranks opposing roster positions (G, F, C) by output volume & matchup fit
    to show which position is best to target against OPP.
    """
    if opp_players_df.empty:
        return pd.DataFrame()

    df = opp_players_df.copy()
    df["POS_GROUP"] = df["POSITION"].apply(pos_bucket)

    grouped = (
        df.groupby("POS_GROUP", as_index=False)
        .agg(
            Active_Rotation=("PLAYER_NAME", "count"),
            Combined_PPG=("PTS", "sum"),
            Combined_RPG=("REB", "sum"),
            Combined_APG=("AST", "sum"),
            Combined_PRA=("PRA", "sum"),
            Avg_L5_PPG=("L5_PTS", "mean"),
        )
        .sort_values("Combined_PRA", ascending=False)
        .reset_index(drop=True)
    )

    rk_opp_pts = int(opp_row["RK_OPP_PTS"])
    rk_pace = int(opp_row["RK_PACE_EST"])

    pos_labels = {
        "G": "Guards (PG / SG)",
        "F": "Forwards (SF / PF)",
        "C": "Centers (C)",
    }
    target_focus = {
        "G": "Perimeter scorers, pull-up guards & primary playmakers",
        "F": "Wing scorers, versatile forwards & rebounding wings",
        "C": "Interior bigs, rim runners & glass cleaners",
    }

    out_rows = []
    for idx, r in grouped.iterrows():
        pg = r["POS_GROUP"]
        rank_num = idx + 1
        opp_boost = "High" if (rk_opp_pts <= 10 or rk_pace <= 10) else ("Moderate" if rk_opp_pts <= 18 else "Tough")
        out_rows.append({
            "OPP Target Rank": f"#{rank_num}",
            "Position": pos_labels.get(pg, pg),
            "Rotation PPG": round(r["Combined_PPG"], 1),
            "Rotation RPG": round(r["Combined_RPG"], 1),
            "Rotation APG": round(r["Combined_APG"], 1),
            "Rotation PRA": round(r["Combined_PRA"], 1),
            "OPP Environment": opp_boost,
            "Best Prop Focus": target_focus.get(pg, "Balanced"),
        })
    return pd.DataFrame(out_rows)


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
    pts_boost: float,
    reb_boost: float,
    ast_boost: float,
) -> dict:
    """
    Computes a clear per-player likelihood (%) to beat `line` using:
    - Season hit rate
    - Last-10 hit rate
    - Head-to-Head (H2H) hit rate vs. opposing team abbreviation
    - Projected mean vs. line + opponent scoring/pace context
    """
    if logs.empty or stat_col not in logs.columns:
        return {
            "season_hr_str": "0/0 (0.0%)",
            "l10_hr_str": "0/0 (0.0%)",
            "l5_hr_str": "0/0 (0.0%)",
            "h2h_str": "0/0 (N/A)",
            "season_avg": 0.0,
            "l5_avg": 0.0,
            "proj_val": 0.0,
            "likelihood_pct": 0.0,
            "verdict": "⚪ NO LOGS",
            "reason": "No game log data available",
        }

    n_all = len(logs)
    hits_all = int((logs[stat_col] > line).sum())
    s_rate = hits_all / n_all

    l10 = logs.head(10)
    l10_rate = int((l10[stat_col] > line).sum()) / max(1, len(l10))

    l5 = logs.head(5)
    l5_rate = int((l5[stat_col] > line).sum()) / max(1, len(l5))

    opp_abbr = str(def_team_row["TEAM_ABBR"]).upper()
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
    opp_soft_bonus = 0.04 if int(def_team_row["RK_OPP_PTS"]) <= 10 else (-0.03 if int(def_team_row["RK_OPP_PTS"]) >= 24 else 0.0)

    # Weighted probability combining Season HR, L10 HR, H2H HR, and projection edge
    raw_prob = (0.40 * s_rate) + (0.30 * l10_rate) + (0.15 * h2h_rate) + (0.15 * (0.5 + proj_edge)) + opp_soft_bonus
    likelihood_pct = round(max(3.0, min(96.0, raw_prob * 100)), 1)

    if likelihood_pct >= 62.0 and proj_val >= line:
        verdict = "🟢 LIKELY TO HIT"
    elif likelihood_pct <= 42.0 or proj_val < (line - 1.5):
        verdict = "🔴 UNLIKELY / FADE"
    else:
        verdict = "🟡 COIN FLIP"

    reasons = [f"Proj {proj_val} vs {line} line", f"L5 avg {l5_avg}"]
    if not h2h_logs.empty:
        reasons.append(f"vs {opp_abbr}: {h2h_str}")
    if boost_val >= 0.8:
        reasons.append(f"+{boost_val:.1f} vacancy boost")

    return {
        "season_hr_str": f"{hits_all}/{n_all} ({s_rate * 100:.1f}%)",
        "l10_hr_str": f"{int((l10[stat_col] > line).sum())}/{len(l10)} ({l10_rate * 100:.0f}%)",
        "l5_hr_str": f"{int((l5[stat_col] > line).sum())}/{len(l5)} ({l5_rate * 100:.0f}%)",
        "h2h_str": h2h_str,
        "season_avg": season_avg,
        "l5_avg": l5_avg,
        "proj_val": proj_val,
        "likelihood_pct": likelihood_pct,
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


# ---------------------------------------------------------
# MAIN APP UI
# ---------------------------------------------------------
st.title("🏀 NBA Pre-Game Matchup, Ladder & Parlay Analyzer")
st.caption("Real 2026–27 rosters & game logs • Best position vs. OPP • Per-player line-beat likelihood & ladder builder.")

with st.spinner("Loading 2026–27 NBA standings and team stats..."):
    try:
        teams_df = fetch_espn_teams_and_standings()
    except Exception as e:
        st.error(f"Could not load NBA standings from ESPN: {e}")
        st.stop()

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
        index=team_names.index("Atlanta Hawks") if "Atlanta Hawks" in team_names else 1,
    )

if away_name == home_name:
    st.warning("Select two different teams to analyze a matchup.")
    st.stop()

away_row = team_map[away_name]
home_row = team_map[home_name]

with st.spinner(f"Fetching real 2026–27 game logs for {away_name} and {home_name}..."):
    away_players, away_logs_map = build_team_player_summary(away_row["TEAM_ID"], away_row["TEAM_ABBR"])
    home_players, home_logs_map = build_team_player_summary(home_row["TEAM_ID"], home_row["TEAM_ABBR"])

all_logs_map = {**away_logs_map, **home_logs_map}

default_out_away = away_players[away_players["INJURY"].str.upper() == "OUT"]["PLAYER_NAME"].tolist() if not away_players.empty else []
default_out_home = home_players[home_players["INJURY"].str.upper() == "OUT"]["PLAYER_NAME"].tolist() if not home_players.empty else []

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

# Top Snapshots
k1, k2, k3, k4 = st.columns(4)
k1.metric(f"{away_row['TEAM_ABBR']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
k2.metric(f"{home_row['TEAM_ABBR']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
k3.metric(f"{away_row['TEAM_ABBR']} OPP PPG", f"{away_row['OPP_PTS']} (#{away_row['RK_OPP_PTS']} Softest)")
k4.metric(f"{home_row['TEAM_ABBR']} OPP PPG", f"{home_row['OPP_PTS']} (#{home_row['RK_OPP_PTS']} Softest)")

active_away = away_players[~away_players["PLAYER_NAME"].isin(out_away)].copy() if not away_players.empty else pd.DataFrame()
active_home = home_players[~home_players["PLAYER_NAME"].isin(out_home)].