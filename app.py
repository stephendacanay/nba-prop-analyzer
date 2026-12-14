from datetime import datetime, timedelta
import json
import math
import os
import re
from zoneinfo import ZoneInfo
from urllib.parse import quote_plus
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

BET_LOG_FILE = "nba_bet_tracker.csv"

if "parlay_legs" not in st.session_state:
    st.session_state.parlay_legs = []
if "book_lines_map" not in st.session_state:
    # Keyed by f"{player_id}_{stat_col}" -> {"line": float, "odds": float, "closing_line": float | None}
    st.session_state.book_lines_map = {}
if "minutes_caps_map" not in st.session_state:
    # Keyed by player_id -> float (0 = no cap)
    st.session_state.minutes_caps_map = {}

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


def decimal_to_implied_prob(odds: float) -> float:
    """Converts decimal odds (e.g. 1.97, 2.00) to implied probability (0..1)."""
    try:
        d = float(odds)
    except Exception:
        return 0.5
    if d <= 1.0:
        return 0.5
    return 1.0 / d


def prob_to_decimal_odds(prob: float) -> str:
    """Converts win probability (0..1) to fair decimal odds (e.g. 1.97, 2.00)."""
    if prob <= 0.01:
        return "100.00"
    if prob >= 0.995:
        return "1.01"
    return f"{1.0 / prob:.2f}"


def compute_ev_pct(win_prob: float, decimal_odds: float) -> float:
    """Expected Value % per unit staked using decimal odds: (p * (dec - 1) - (1 - p)) * 100."""
    try:
        dec = max(1.0, float(decimal_odds))
    except Exception:
        dec = 1.91
    profit_if_win = max(0.0, dec - 1.0)
    ev = (win_prob * profit_if_win) - (1.0 - win_prob)
    return round(ev * 100.0, 2)


def compute_clv_pct(bet_line: float, closing_line: float, side: str = "Over") -> float:
    """Computes percentage Closing Line Value (CLV) relative to the closing prop line."""
    if closing_line <= 0:
        return 0.0
    if str(side).lower() == "over":
        return round(((closing_line - bet_line) / max(1.0, closing_line)) * 100.0, 2)
    return round(((bet_line - closing_line) / max(1.0, closing_line)) * 100.0, 2)




ODDS_API_MARKET_MAP = {
    "PTS": "player_points",
    "REB": "player_rebounds",
    "AST": "player_assists",
    "PRA": "player_points_rebounds_assists",
    "PR": "player_points_rebounds",
    "PA": "player_points_assists",
    "RA": "player_rebounds_assists",
    "FG3M": "player_threes",
}


def _norm_player_name(name: str) -> str:
    s = str(name).lower().strip()
    for suffix in [" jr.", " sr.", " iii", " ii", " iv", " jr", " sr"]:
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
    return "".join(ch for ch in s if ch.isalnum() or ch == " ")


@st.cache_data(ttl=300)
def fetch_live_market_player_props(
    away_name: str,
    home_name: str,
    away_abbr: str,
    home_abbr: str,
    odds_api_key: str = "",
) -> tuple[dict, str]:
    """
    Fetches live sportsbook player prop lines & decimal odds for the selected matchup.
    1) If an Odds API key is supplied, pulls real-time US/international sportsbook player prop lines.
    2) Also checks ESPN scoreboard/event summary prop feeds when available.
    Returns (lines_by_norm_name_and_stat, status_message).
    """
    result_map: dict[tuple[str, str], dict] = {}
    api_key = str(odds_api_key or "").strip()

    if api_key:
        try:
            ev_url = "https://api.the-odds-api.com/v4/sports/basketball_nba/events"
            ev_resp = requests.get(ev_url, params={"apiKey": api_key}, timeout=15)
            if ev_resp.status_code == 200:
                events = ev_resp.json()
                matched_event_id = None
                for ev in events:
                    h_t = str(ev.get("home_team", "")).lower()
                    a_t = str(ev.get("away_team", "")).lower()
                    if (home_name.lower() in h_t or h_t in home_name.lower()) and (
                        away_name.lower() in a_t or a_t in away_name.lower()
                    ):
                        matched_event_id = ev.get("id")
                        break
                if matched_event_id:
                    markets_str = ",".join(ODDS_API_MARKET_MAP.values())
                    props_url = f"https://api.the-odds-api.com/v4/sports/basketball_nba/events/{matched_event_id}/odds"
                    p_resp = requests.get(
                        props_url,
                        params={
                            "apiKey": api_key,
                            "regions": "us,eu",
                            "markets": markets_str,
                            "oddsFormat": "decimal",
                        },
                        timeout=15,
                    )
                    if p_resp.status_code == 200:
                        pdata = p_resp.json()
                        rev_mkt = {v: k for k, v in ODDS_API_MARKET_MAP.items()}
                        bookmakers = pdata.get("bookmakers", [])
                        # Collect consensus / sharpest book line per player & stat
                        bucket: dict[tuple[str, str], list[dict]] = {}
                        for bm in bookmakers:
                            bm_title = bm.get("title", "Market")
                            for mkt in bm.get("markets", []):
                                stat_c = rev_mkt.get(mkt.get("key", ""))
                                if not stat_c:
                                    continue
                                by_player: dict[str, dict] = {}
                                for out in mkt.get("outcomes", []):
                                    p_desc = str(out.get("description", "")).strip()
                                    side_name = str(out.get("name", "")).strip()
                                    pt_line = out.get("point")
                                    price = out.get("price")
                                    if not p_desc or pt_line is None or price is None:
                                        continue
                                    norm_p = _norm_player_name(p_desc)
                                    entry = by_player.setdefault(
                                        norm_p,
                                        {"line": float(pt_line), "over_odds": 1.91, "under_odds": 1.91, "book": bm_title},
                                    )
                                    entry["line"] = float(pt_line)
                                    if side_name.lower() == "over":
                                        entry["over_odds"] = round(float(price), 2)
                                    elif side_name.lower() == "under":
                                        entry["under_odds"] = round(float(price), 2)
                                for norm_p, info in by_player.items():
                                    bucket.setdefault((norm_p, stat_c), []).append(info)

                        for k_pair, entries in bucket.items():
                            # Median line across books + corresponding odds
                            entries_sorted = sorted(entries, key=lambda x: x["line"])
                            mid_entry = entries_sorted[len(entries_sorted) // 2]
                            result_map[k_pair] = mid_entry

                        if result_map:
                            return result_map, f"✅ Loaded {len(result_map)} live market player prop lines from Odds API ({len(bookmakers)} books)."
                        return {}, "⚠️ Game found on Odds API, but player prop markets are not posted yet for this matchup."
                else:
                    return {}, f"⚠️ Matchup {away_abbr} @ {home_abbr} not currently listed on Odds API."
            else:
                return {}, f"⚠️ Odds API returned status {ev_resp.status_code}. Check your API key or quota."
        except Exception as exc:
            return {}, f"⚠️ Could not reach Odds API: {exc}"

    # Fallback check: ESPN scoreboard / summary props (free, no key required)
    try:
        sb = requests.get(f"{ESPN_BASE}/scoreboard", headers=HEADERS, timeout=12).json()
        target_event_id = None
        for ev in sb.get("events", []):
            comps = ev.get("competitions", [{}])[0].get("competitors", [])
            abbrs = {c.get("team", {}).get("abbreviation", "").upper() for c in comps}
            if away_abbr.upper() in abbrs and home_abbr.upper() in abbrs:
                target_event_id = str(ev.get("id", ""))
                break
        if target_event_id:
            summ = requests.get(f"{ESPN_BASE}/summary?event={target_event_id}", headers=HEADERS, timeout=12).json()
            pickcenter = summ.get("pickcenter", [])
            for pc in pickcenter:
                for prop in pc.get("playerProps", []) or []:
                    ath_name = prop.get("athlete", {}).get("displayName", "")
                    stat_txt = str(prop.get("type", {}).get("name", "")).upper()
                    line_v = prop.get("line")
                    if ath_name and line_v is not None:
                        s_code = "PTS" if "POINT" in stat_txt else ("REB" if "REBOUND" in stat_txt else ("AST" if "ASSIST" in stat_txt else ("FG3M" if "THREE" in stat_txt or "3PT" in stat_txt else "")))
                        if s_code:
                            result_map[(_norm_player_name(ath_name), s_code)] = {
                                "line": float(line_v),
                                "over_odds": 1.91,
                                "under_odds": 1.91,
                                "book": "ESPN PickCenter",
                            }
            if result_map:
                return result_map, f"✅ Loaded {len(result_map)} live ESPN PickCenter prop lines."
    except Exception:
        pass

    return {}, "ℹ️ Enter a free The-Odds-API key in the sidebar to auto-pull live sportsbook main lines (e.g., 21.5 PTS Over/Under + real decimal odds), or type custom lines below."


def build_statmuse_ask_url(query_text: str) -> str:
    """Builds a direct StatMuse natural-language NBA query URL."""
    slug = re.sub(r"[^a-z0-9\s-]", "", str(query_text).lower()).strip()
    slug = re.sub(r"\s+", "-", slug)
    return f"https://www.statmuse.com/nba/ask/{slug}"


@st.cache_data(ttl=900)
def fetch_statmuse_player_snapshot(player_name: str, opp_abbr: str = "", stat_col: str = "PTS") -> dict:
    """
    Queries StatMuse for player context & generates verified StatMuse natural-language query links
    (season splits, vs opponent gamelog, and without-teammate splits) so every player has instant
    StatMuse verification alongside live ESPN logs.
    """
    clean_p = str(player_name).strip()
    stat_word_map = {
        "PTS": "points",
        "REB": "rebounds",
        "AST": "assists",
        "PRA": "points rebounds assists",
        "PR": "points rebounds",
        "PA": "points assists",
        "RA": "rebounds assists",
        "FG3M": "three pointers",
    }
    stat_word = stat_word_map.get(stat_col, "points")
    season_url = build_statmuse_ask_url(f"{clean_p} stats this season")
    gamelog_url = build_statmuse_ask_url(f"{clean_p} {stat_word} gamelog this season")
    vs_opp_url = (
        build_statmuse_ask_url(f"{clean_p} gamelog vs {opp_abbr}")
        if opp_abbr
        else build_statmuse_ask_url(f"{clean_p} last 10 games gamelog")
    )

    summary_line = ""
    try:
        resp = requests.get(
            season_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=8,
        )
        if resp.status_code == 200:
            m_desc = re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']', resp.text, re.I)
            if m_desc:
                summary_line = m_desc.group(1).strip()
    except Exception:
        pass

    return {
        "summary": summary_line,
        "season_url": season_url,
        "gamelog_url": gamelog_url,
        "vs_opp_url": vs_opp_url,
    }


@st.cache_data(ttl=600)
def fetch_rotowire_lineups_and_minutes(away_abbr: str, home_abbr: str) -> tuple[dict, list[str], str]:
    """
    Pulls RotoWire NBA Daily Starting Lineups, status badges (Confirmed / Expected / OUT / GTD),
    and projected minutes from RotoWire's public daily lineups page when posted.
    Returns (rotowire_player_map_by_norm_name, confirmed_out_names, status_banner).
    """
    rw_players: dict[str, dict] = {}
    rw_out_names: list[str] = []
    url = "https://www.rotowire.com/basketball/nba-lineups.php"
    try:
        resp = requests.get(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
            timeout=12,
        )
        if resp.status_code != 200:
            return {}, [], f"ℹ️ RotoWire lineups feed returned HTTP {resp.status_code}; using ESPN roster + injury report."

        html_txt = resp.text
        # Parse lineup boxes matching away_abbr and home_abbr
        boxes = re.findall(r'<div class="lineup is-nba".*?</div>\s*</div>\s*</div>', html_txt, re.S)
        target_abbrs = {away_abbr.upper(), home_abbr.upper()}
        matched_boxes = 0

        for box in boxes:
            abbrs_in_box = re.findall(r'<div class="lineup__abbr">([A-Z]{2,3})</div>', box)
            if not (set(abbrs_in_box) & target_abbrs):
                continue
            matched_boxes += 1
            status_m = re.search(r'<li class="lineup__status[^"]*">([^<]+)</li>', box)
            lineup_status = status_m.group(1).strip() if status_m else "Expected"

            # Extract player entries + optional projected minutes / injury tag
            li_items = re.findall(r'<li class="lineup__player[^"]*".*?</li>', box, re.S)
            for li in li_items:
                name_m = re.search(r'title="([^"]+)"', li) or re.search(r'>([A-Z][a-zA-Z.\' -]+)<', li)
                if not name_m:
                    continue
                p_name = name_m.group(1).strip()
                norm_n = _norm_player_name(p_name)
                inj_m = re.search(r'<span class="lineup__inj">([^<]+)</span>', li)
                inj_tag = inj_m.group(1).strip().upper() if inj_m else ""
                min_m = re.search(r'(\d{1,2}(?:\.\d)?)\s*(?:min|MIN|m)\b', li)
                proj_m = float(min_m.group(1)) if min_m else None

                is_starter = "is-pct-play" in li or "lineup__player" in li
                rw_players[norm_n] = {
                    "name": p_name,
                    "status": lineup_status,
                    "injury": inj_tag,
                    "rw_proj_min": proj_m,
                    "is_starter": is_starter,
                }
                if inj_tag == "OUT":
                    rw_out_names.append(p_name)

        if rw_players:
            return (
                rw_players,
                list(dict.fromkeys(rw_out_names)),
                f"✅ Synced RotoWire NBA Daily Lineups ({len(rw_players)} players tracked; {len(rw_out_names)} OUT flags).",
            )
        return {}, [], "ℹ️ RotoWire matchup card not posted yet for this slate; using live ESPN game logs & injury feed."
    except Exception as exc:
        return {}, [], f"ℹ️ RotoWire feed unavailable ({exc}); using live ESPN game logs & injury feed."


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
            vuln_hits = []
            for _, r in sub.iterrows():
                pg = r["POS_GROUP"]
                for val_c, rk_c, s_name in stat_checks:
                    rk_val = int(r[rk_c])
                    if rk_val <= 10:
                        vuln_hits.append((rk_val, pg, s_name, float(r[val_c])))
            vuln_hits.sort(key=lambda x: x[0])
            for rk_val, pg, s_name, avg_alwd in vuln_hits[:5]:
                weaknesses.append(
                    f"Weak vs {pos_label_map.get(pg, pg)} {s_name}: Allows {avg_alwd:.1f}/G (#{rk_val} softest in NBA)"
                )

            f_row = sub[sub["POS_GROUP"] == "F"]
            c_row = sub[sub["POS_GROUP"] == "C"]
            g_row = sub[sub["POS_GROUP"] == "G"]

            if not f_row.empty and int(f_row.iloc[0]["PTS_ALWD_SOFT_RK"]) <= 10:
                tags.append("Gives up Physical / Paint Forwards")
            if not c_row.empty and int(c_row.iloc[0]["REB_ALWD_SOFT_RK"]) <= 10:
                tags.append("Vulnerable on Offensive Glass / Second Chance")
            if not g_row.empty:
                gr = g_row.iloc[0]
                if int(gr["3PM_ALWD_SOFT_RK"]) <= 10:
                    tags.append("Over-helps / Opens Kickout 3s")
                elif int(gr["PTS_ALWD_SOFT_RK"]) <= 10:
                    tags.append("Drops / Soft vs Pull-Up & Midrange")

    if not weaknesses:
        weaknesses.append("No major positional leaks (Top-10 softest); plays balanced defensive coverage.")

    dedup_tags = list(dict.fromkeys(tags))
    return dedup_tags, weaknesses


def compute_game_pace_total_context(away_row: pd.Series, home_row: pd.Series) -> dict:
    """
    Computes game-level combined PPG, pace softness rank (#1=fastest, #30=slowest),
    and a multiplicative + additive adjustment affecting Overs.
    """
    away_ppg = float(away_row.get("PTS", 112.0))
    home_ppg = float(home_row.get("PTS", 112.0))
    away_opp = float(away_row.get("OPP_PTS", 112.0))
    home_opp = float(home_row.get("OPP_PTS", 112.0))

    # Expected game total anchored around team offense & opponent defense
    proj_total = round(((away_ppg + home_opp) + (home_ppg + away_opp)) / 2.0, 1)
    combined_ppg = round(away_ppg + home_ppg, 1)

    away_pace_rk = int(away_row.get("PACE_SOFTNESS_RK", 15))
    home_pace_rk = int(home_row.get("PACE_SOFTNESS_RK", 15))
    avg_pace_rk = round((away_pace_rk + home_pace_rk) / 2.0, 1)

    # League baseline total ~224.0; pace rank 15.5 is neutral
    total_delta = (proj_total - 224.0) / 14.0  # e.g. 214 -> -0.71, 236 -> +0.86
    pace_rk_delta = (15.5 - avg_pace_rk) / 14.5  # #29 -> -0.93 (slow), #1 -> +1.0 (fast)

    # Stat multiplier for Overs (clamped to [-0.08, +0.08])
    over_mult = 1.0 + max(-0.08, min(0.08, (0.045 * total_delta) + (0.035 * pace_rk_delta)))
    # Direct probability shift for Overs (clamped to [-0.06, +0.06])
    over_prob_adj = max(-0.06, min(0.06, (0.03 * total_delta) + (0.025 * pace_rk_delta)))

    if proj_total >= 232.0 or avg_pace_rk <= 8:
        tempo_label = f"⚡ Fast / High-Total ({proj_total} Proj | Pace #{avg_pace_rk:.0f})"
    elif proj_total <= 217.5 or avg_pace_rk >= 24:
        tempo_label = f"🐢 Slow / Low-Total ({proj_total} Proj | Pace #{avg_pace_rk:.0f})"
    else:
        tempo_label = f"⚖️ Mid Tempo ({proj_total} Proj | Pace #{avg_pace_rk:.0f})"

    return {
        "proj_total": proj_total,
        "combined_ppg": combined_ppg,
        "avg_pace_rk": avg_pace_rk,
        "over_mult": round(over_mult, 4),
        "over_prob_adj": round(over_prob_adj, 4),
        "tempo_label": tempo_label,
    }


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


PH_TZ = ZoneInfo("Asia/Manila")
ROLLOVER_HOUR_PH = 1  # 1:00 AM PH time (12:00 PM ET)


def get_target_slate_date_ph(rollover_hour: int = ROLLOVER_HOUR_PH):
    """
    Returns the target US NBA slate date based on PH time.
    At 1:00 AM PHT (12:00 PM ET), switches to the upcoming PH-morning US slate
    (which is yesterday's US calendar date: now_ph.date() - 1 day).
    Before 1:00 AM PHT, keeps the previous day's US slate (now_ph.date() - 2 days).
    """
    now_ph = datetime.now(PH_TZ)
    slate_dt = (
        now_ph.date() - timedelta(days=1)
        if now_ph.hour >= rollover_hour
        else now_ph.date() - timedelta(days=2)
    )
    return slate_dt, now_ph


@st.cache_data(ttl=300)
def fetch_todays_nba_scoreboard(slate_yyyymmdd: str | None = None) -> list[dict]:
    """Fetches all games on the target NBA slate from the public ESPN scoreboard endpoint."""
    games = []
    try:
        if not slate_yyyymmdd:
            slate_dt, _ = get_target_slate_date_ph()
            slate_yyyymmdd = slate_dt.strftime("%Y%m%d")
        sb = requests.get(
            f"{ESPN_BASE}/scoreboard",
            params={"dates": slate_yyyymmdd},
            headers=HEADERS,
            timeout=15,
        ).json()
        for ev in sb.get("events", []):
            comps = ev.get("competitions", [{}])[0].get("competitors", [])
            if len(comps) < 2:
                continue
            home_c = next((c for c in comps if c.get("homeAway") == "home"), comps[0])
            away_c = next((c for c in comps if c.get("homeAway") == "away"), comps[1])
            status_txt = ev.get("status", {}).get("type", {}).get("shortDetail", "Scheduled")
            state_txt = ev.get("status", {}).get("type", {}).get("state", "pre")
            odds_list = ev.get("competitions", [{}])[0].get("odds", [])
            spread_val = 0.0
            if odds_list:
                try:
                    spread_val = float(odds_list[0].get("spread", 0.0) or 0.0)
                except Exception:
                    spread_val = 0.0
            games.append({
                "event_id": str(ev.get("id", "")),
                "away_id": str(away_c.get("team", {}).get("id", "")),
                "away_name": str(away_c.get("team", {}).get("displayName", "")),
                "away_abbr": str(away_c.get("team", {}).get("abbreviation", "")),
                "home_id": str(home_c.get("team", {}).get("id", "")),
                "home_name": str(home_c.get("team", {}).get("displayName", "")),
                "home_abbr": str(home_c.get("team", {}).get("abbreviation", "")),
                "status": status_txt,
                "state": state_txt,
                "home_spread": spread_val,
            })
    except Exception:
        pass
    return games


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
        ranked = sub_mat.sort_values([soft_rk_col, val_col], ascending=[True, False]).reset_index(drop=True)
        best = ranked.iloc[0]
        second = ranked.iloc[1] if len(ranked) > 1 else best

        best_pg = best["POS_GROUP"]
        best_rk = int(best[soft_rk_col])
        best_val = float(best[val_col])
        runner_pg = second["POS_GROUP"]
        runner_rk = int(second[soft_rk_col])

        if best_rk <= 9:
            spot_tag = "🟢 SMASH"
        elif best_rk <= 16:
            spot_tag = "🟡 LEAN"
        else:
            spot_tag = "🔴 TOUGH"

        rows.append({
            "Stat Market": stat_label,
            "Best Position to Target": f"{pos_full.get(best_pg, best_pg)}",
            f"{opp_abbr} Given Up / G": best_val,
            "Softness Rank (#1=Softest)": f"#{best_rk} Softest",
            "Spot Rating": spot_tag,
            "2nd Best Position": f"{runner_pg} (#{runner_rk} Soft)",
        })

    return pd.DataFrame(rows)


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

            # Scale vacancy minute gain gently and cap total vacancy minute boost at +2.5 min
            added_min = min(2.0, out_p["MIN"] * 0.14 * w)
            min_b[aid] = min(2.5, min_b[aid] + added_min)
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
    odds: float,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    game_ctx: dict,
    pts_boost: float,
    reb_boost: float,
    ast_boost: float,
    min_boost: float = 0.0,
    side: str = "Over",
    is_home_game: bool = True,
    team_spread: float = 0.0,
    minutes_cap: float = 0.0,
    rotowire_proj_min: float | None = None,
    rotowire_role_tag: str = "",
    out_teammates: list[str] | None = None,
    opp_recent_pos_hits: list[str] | None = None,
) -> dict:
    """
    Computes per-player likelihood (%), EV%, and edge vs real sportsbook odds,
    incorporating position-vs-opponent stats, game pace/total, projected minutes,
    median consistency, and teammate vacancy boosts.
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

    # Anchor projected minutes to real game minutes (season MPG & L5 MPG) + RotoWire projected minutes when available
    season_min = round(float(logs["MIN"].mean()), 1) if not logs.empty and "MIN" in logs.columns else float(player_row.get("MIN", 0.0))
    l5_min = round(float(logs.head(5)["MIN"].mean()), 1) if not logs.empty and "MIN" in logs.columns else season_min

    base_min_est = (0.65 * season_min) + (0.35 * l5_min)
    if rotowire_proj_min is not None and float(rotowire_proj_min) > 0:
        base_min_est = (0.50 * float(rotowire_proj_min)) + (0.50 * base_min_est)

    # Cap how far a player's projected minutes can drift above their actual game minutes
    max_actual_min = max(season_min, l5_min, float(rotowire_proj_min or 0.0))
    realistic_ceiling = min(37.5, max(10.0, max_actual_min + 2.0))
    capped_min_boost = max(0.0, min(float(min_boost), max(0.0, realistic_ceiling - base_min_est)))

    raw_proj_min = base_min_est + capped_min_boost
    raw_proj_min = max(4.0, min(realistic_ceiling, raw_proj_min))

    # Blowout / Spread & Minutes-Cap adjustments
    abs_spread = abs(float(team_spread))
    blowout_risk = abs_spread >= 11.5
    blowout_min_cut = 0.0
    if blowout_risk and raw_proj_min >= 24.0:
        blowout_min_cut = min(3.5, (abs_spread - 10.5) * 0.45)
    elif blowout_risk and raw_proj_min < 18.0:
        blowout_min_cut = -min(1.5, (abs_spread - 10.5) * 0.2)

    proj_min = round(max(4.0, min(realistic_ceiling, raw_proj_min - blowout_min_cut)), 1)
    if float(minutes_cap) > 0:
        proj_min = round(min(proj_min, float(minutes_cap)), 1)
    low_min_flag = proj_min < 20.0

    # Back-to-Back (B2B) / Rest detection from latest game date vs current date
    is_b2b = False
    days_rest = None
    if not logs.empty and "GAME_DATE" in logs.columns:
        last_dt = pd.to_datetime(logs["GAME_DATE"].iloc[0], errors="coerce")
        if pd.notna(last_dt):
            today_dt = pd.Timestamp.now().normalize()
            diff_days = int((today_dt - last_dt.normalize()).days)
            if diff_days >= 0:
                days_rest = diff_days
                is_b2b = diff_days <= 1

    if logs.empty or stat_col not in logs.columns:
        implied_p = decimal_to_implied_prob(odds)
        return {
            "line_used": line,
            "odds_used": round(float(odds), 2),
            "implied_pct": round(implied_p * 100, 1),
            "ev_pct": compute_ev_pct(0.0, odds),
            "edge_pct": round(-implied_p * 100, 1),
            "season_hr_str": "0/0 (0.0%)",
            "l10_hr_str": "0/0 (0.0%)",
            "l5_hr_str": "0/0 (0.0%)",
            "l5_dots": "-----",
            "h2h_str": "0/0 (N/A)",
            "season_avg": 0.0,
            "median_val": 0.0,
            "floor_p25": 0.0,
            "ceil_p75": 0.0,
            "l5_avg": 0.0,
            "l5_delta": 0.0,
            "split_avg": 0.0,
            "home_avg": 0.0,
            "away_avg": 0.0,
            "pos_rel_pct": 0.0,
            "blowout_risk": blowout_risk,
            "is_b2b": is_b2b,
            "proj_val": 0.0,
            "proj_min": proj_min,
            "low_min_flag": low_min_flag,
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
            "one_line_reason": "No game log data available.",
            "why_bullets": ["No 2026–27 game logs available yet for this player."],
        }

    is_over = side == "Over"
    hit_series = (logs[stat_col] > line) if is_over else (logs[stat_col] < line)
    l10_series = (logs.head(10)[stat_col] > line) if is_over else (logs.head(10)[stat_col] < line)
    l5_series = (logs.head(5)[stat_col] > line) if is_over else (logs.head(5)[stat_col] < line)

    n_all = len(logs)
    hits_all = int(hit_series.sum())
    s_rate = hits_all / n_all

    l10 = logs.head(10)
    l10_rate = int(l10_series.sum()) / max(1, len(l10))

    l5 = logs.head(5)
    l5_hits = int(l5_series.sum())
    l5_rate = l5_hits / max(1, len(l5))
    l5_dots = "".join(["🟢" if bool(x) else "🔴" for x in l5_series.tolist()])

    h2h_logs = logs[logs["OPP_ABBR"] == opp_abbr]
    if not h2h_logs.empty:
        h2h_hits = int(((h2h_logs[stat_col] > line) if is_over else (h2h_logs[stat_col] < line)).sum())
        h2h_rate = h2h_hits / len(h2h_logs)
        h2h_str = f"{h2h_hits}/{len(h2h_logs)} ({h2h_rate * 100:.0f}%)"
    else:
        h2h_rate = s_rate
        h2h_str = "0/0 (First H2H)"

    season_avg = round(float(logs[stat_col].mean()), 1)
    median_val = round(float(logs[stat_col].median()), 1)
    floor_p25 = round(float(logs[stat_col].quantile(0.25)), 1)
    ceil_p75 = round(float(logs[stat_col].quantile(0.75)), 1)
    l5_avg = round(float(l5[stat_col].mean()), 1)
    l5_delta = round(l5_avg - season_avg, 1)

    # Home / Away splits
    home_logs = logs[logs["MATCHUP"].astype(str).str.contains("vs", case=False, na=False)]
    away_logs = logs[logs["MATCHUP"].astype(str).str.contains("@", case=False, na=False)]
    home_avg = round(float(home_logs[stat_col].mean()), 1) if not home_logs.empty else season_avg
    away_avg = round(float(away_logs[stat_col].mean()), 1) if not away_logs.empty else season_avg
    split_avg = home_avg if is_home_game else away_avg

    min_ratio = max(0.75, min(1.18, proj_min / max(10.0, season_min)))
    min_trend_adj = ((min_ratio - 1.0) * 0.28) if is_over else -((min_ratio - 1.0) * 0.24)

    pos_rel_diff = ((pos_alwd_val - league_pos_avg) / max(1.0, league_pos_avg)) if league_pos_avg > 0 else 0.0
    pos_rel_pct = round(pos_rel_diff * 100.0, 1)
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

    dir_sign = 1.0 if is_over else -1.0
    pace_mult = game_ctx["over_mult"] if is_over else (2.0 - game_ctx["over_mult"])
    pace_prob_adj = game_ctx["over_prob_adj"] if is_over else -game_ctx["over_prob_adj"]

    # Blend Season (50%), Last-5 Role Trend (30%), and Home/Away Venue Split (20%)
    blended_base = (0.50 * season_avg) + (0.30 * l5_avg) + (0.20 * split_avg)
    scheme_pts_boost = round(scheme_adj * max(2.5, line * 0.30), 1) if stat_col in ("PTS", "PRA", "PR", "PA") else 0.0
    b2b_stat_mult = 0.965 if (is_b2b and stat_col in ("PTS", "FG3M", "PRA", "PR", "PA")) else (0.985 if is_b2b else 1.0)
    proj_val = round(
        ((blended_base * pos_stat_mult * pace_mult * min_ratio * b2b_stat_mult) + (dir_sign * (boost_val + scheme_pts_boost))),
        1,
    )

    proj_edge = ((proj_val - line) / max(1.0, line)) if is_over else ((line - proj_val) / max(1.0, line))

    pos_adj = dir_sign * (((15.5 - pos_soft_rk) / 14.5) * 0.085)
    def_adj = dir_sign * (((15.5 - def_soft_rk) / 14.5) * 0.03)
    eff_scheme_adj = scheme_adj if is_over else (-scheme_adj * 0.6)

    # Split & B2B probability shifts
    split_diff_ratio = max(-0.15, min(0.15, (split_avg - season_avg) / max(1.0, season_avg)))
    split_prob_adj = dir_sign * (split_diff_ratio * 0.14)
    b2b_prob_adj = (-0.025 if is_over else 0.02) if is_b2b else 0.0
    blowout_prob_adj = (-0.03 if is_over else 0.025) if (blowout_risk and raw_proj_min >= 24.0) else 0.0

    if is_over:
        median_adj = 0.02 if median_val > line else (-0.02 if median_val < (line - 1.0) else 0.0)
    else:
        median_adj = 0.02 if median_val < line else (-0.02 if median_val > (line + 1.0) else 0.0)

    low_min_prob_adj = -0.025 if low_min_flag else 0.0
    sample_conf = min(1.0, n_all / 8.0)

    raw_prob = (
        (0.32 * s_rate)
        + (0.26 * l10_rate)
        + (0.10 * l5_rate)
        + (0.12 * h2h_rate)
        + (0.20 * (0.5 + proj_edge))
        + pos_adj
        + def_adj
        + eff_scheme_adj
        + pace_prob_adj
        + min_trend_adj
        + split_prob_adj
        + b2b_prob_adj
        + blowout_prob_adj
        + median_adj
        + low_min_prob_adj
    )
    shrunk_prob = 0.5 + sample_conf * (raw_prob - 0.5)
    likelihood_pct = round(max(3.0, min(96.0, shrunk_prob * 100)), 1)
    grade = format_matchup_grade(likelihood_pct)

    implied_p = decimal_to_implied_prob(odds)
    implied_pct = round(implied_p * 100.0, 1)
    edge_pct = round(likelihood_pct - implied_pct, 1)
    ev_pct = compute_ev_pct(likelihood_pct / 100.0, odds)

    favorable_proj = (proj_val >= line) if is_over else (proj_val <= line)
    if likelihood_pct >= 62.0 and favorable_proj and ev_pct >= 0.0:
        verdict = "🟢 GOOD BET"
    elif likelihood_pct >= 60.0 and favorable_proj:
        verdict = "🟢 LEAN / GOOD"
    elif likelihood_pct <= 42.0 or not favorable_proj:
        verdict = "🔴 FADE / TOUGH"
    else:
        verdict = "🟡 COIN FLIP"

    tags_disp = ", ".join(detected_tags) if detected_tags else "Neutral / Balanced ESPN Profile"
    pos_vs_lg_txt = (
        f"vs {league_pos_avg} lg avg ({pos_rel_diff * 100:+.1f}%)" if league_pos_avg > 0 else ""
    )

    venue_tag = "Home" if is_home_game else "Away"
    why_bullets = [
        f"**Averages, Floor/Ceiling & Projection:** Season avg **{season_avg}** | Median **{median_val}** | Floor–Ceiling (P25–P75) **{floor_p25}–{ceil_p75}** | Last 5 **{l5_avg}** ({l5_delta:+.1f} vs season, {l5_dots}) → Projected **{proj_val}** vs **{line}** ({side} @ `{float(odds):.2f}` | Implied **{implied_pct}%**, Edge **{edge_pct:+.1f}%**, EV **{ev_pct:+.1f}%**).",
        f"**Hit Rates & Venue Splits:** Season **{hits_all}/{n_all} ({s_rate * 100:.0f}%)**, Last 10 **{int(l10_series.sum())}/{len(l10)} ({l10_rate * 100:.0f}%)**, H2H vs `{opp_abbr}` **{h2h_str}** | **{venue_tag} Split: {split_avg}** (Home **{home_avg}** / Away **{away_avg}**).",
        f"**Position & Defense Relative to League ({p_pos} vs `{opp_abbr}`):** `{opp_abbr}` ranks **#{pos_soft_rk} Softest** vs **{p_pos}** ({pos_alwd_val} {stat_col} allowed {pos_vs_lg_txt}) and **#{def_soft_rk} Softest** overall ({def_team_row['OPP_PTS']} OPP PPG).",
        f"**Pace, Blowout & Rest Context:** {game_ctx['tempo_label']} (Combined PPG: **{game_ctx['combined_ppg']}**)"
        + (f" • 🚨 **Blowout Risk ({team_spread:+.1f} spread)**" if blowout_risk else "")
        + (" • 🔋 **Back-to-Back (B2B) fatigue flag**" if is_b2b else ""),
        f"**Minutes & Role Check:** Projected **{proj_min:.1f} MIN** (Season **{season_min:.1f}** / L5 **{l5_min:.1f}**"
        + (f" / Cap **{float(minutes_cap):.0f}m**" if float(minutes_cap) > 0 else "")
        + ")"
        + (" ⚠️ **Bench / Low-Minutes (<20 MIN) variance flag**" if low_min_flag else " (Solid rotation minutes)"),
        f"**Auto ESPN Style & Tendency Fit ({arch} | {tags_disp}):** "
        + ("; ".join(scheme_reasons) if scheme_reasons else "Neutral fit from ESPN team & positional stats")
        + f" (fit shift: {scheme_adj * 100:+.1f}%).",
    ]

    if boost_val >= 0.6 or min_boost >= 0.8:
        why_bullets.append(
            f"**Teammate Vacancy Boost:** +{boost_val:.1f} expected {stat_col} boost (+{min_boost:.1f} projected min) from ruled-out teammates."
        )

    short_reasons = [
        f"Proj {proj_val} vs {line}",
        f"EV {ev_pct:+.1f}%",
        f"#{pos_soft_rk} Soft vs {p_pos}",
        f"{proj_min:.0f}m" + ("⚠️" if low_min_flag else ""),
    ]
    one_line_reason = (
        f"Proj {proj_val} vs {line} ({proj_min:.0f}m) • #{pos_soft_rk} soft vs {p_pos} • {game_ctx['tempo_label'].split('(')[0].strip()}"
    )

    out_dict = {
        "line_used": line,
        "odds_used": round(float(odds), 2),
        "implied_pct": implied_pct,
        "ev_pct": ev_pct,
        "edge_pct": edge_pct,
        "season_hr_str": f"{hits_all}/{n_all} ({s_rate * 100:.1f}%)",
        "l10_hr_str": f"{int(l10_series.sum())}/{len(l10)} ({l10_rate * 100:.0f}%)",
        "l5_hr_str": f"{l5_hits}/{len(l5)} ({l5_rate * 100:.0f}%)",
        "l5_dots": l5_dots,
        "h2h_str": h2h_str,
        "season_avg": season_avg,
        "median_val": median_val,
        "floor_p25": floor_p25,
        "ceil_p75": ceil_p75,
        "l5_avg": l5_avg,
        "l5_delta": l5_delta,
        "split_avg": split_avg,
        "home_avg": home_avg,
        "away_avg": away_avg,
        "pos_rel_pct": pos_rel_pct,
        "blowout_risk": blowout_risk,
        "is_b2b": is_b2b,
        "proj_val": proj_val,
        "proj_min": proj_min,
        "low_min_flag": low_min_flag,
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
        "one_line_reason": one_line_reason,
        "why_bullets": why_bullets,
    }
    over_desc, under_desc = build_over_under_descriptions(
        player_name=str(player_row.get("PLAYER_NAME", "Player")),
        stat_col=stat_col,
        line=line,
        logs=logs,
        def_team_row=def_team_row,
        pos_matrix_df=pos_matrix_df,
        game_ctx=game_ctx,
        proj_val=proj_val,
        proj_min=proj_min,
        p_pos=p_pos,
    )
    out_dict["over_desc"] = over_desc
    out_dict["under_desc"] = under_desc
    out_dict["supporting_analysis"] = build_supporting_analysis_card(
        player_row=player_row,
        stat_col=stat_col,
        line=line,
        side=side,
        logs=logs,
        def_team_row=def_team_row,
        pos_matrix_df=pos_matrix_df,
        game_ctx=game_ctx,
        proj_val=proj_val,
        proj_min=proj_min,
        p_pos=p_pos,
        team_spread=team_spread,
        out_teammates=out_teammates or [],
        opp_recent_pos_hits=opp_recent_pos_hits or [],
        detected_tags=detected_tags,
    )
    out_dict["card_stats"] = compute_prop_card_stats(
        player_row=player_row,
        stat_col=stat_col,
        line=line,
        side=side,
        logs=logs,
        def_team_row=def_team_row,
        pos_matrix_df=pos_matrix_df,
        proj_min=proj_min,
    )
    return out_dict




def build_over_under_descriptions(
    player_name: str,
    stat_col: str,
    line: float,
    logs: pd.DataFrame,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    game_ctx: dict,
    proj_val: float,
    proj_min: float,
    p_pos: str,
) -> tuple[str, str]:
    """
    Generates concise scout-style narrative descriptions explaining why a player is
    a good candidate for OVER and why a player is a good candidate for UNDER,
    grounded in recent vs season averages, home/away splits, opponent matchup, and minutes.
    """
    opp_abbr = str(def_team_row.get("TEAM_ABBR", "OPP")).upper()
    opp_ppg = float(def_team_row.get("OPP_PTS", 112.0))
    def_soft_rk = int(def_team_row.get("DEF_SOFTNESS_RK", 15))
    def_tough_rk = int(def_team_row.get("DEF_TOUGHNESS_RK", 15))

    pos_soft_rk = 15
    pos_alwd_val = 0.0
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
        m_sub = pos_matrix_df[
            (pos_matrix_df["OPP_ABBR"] == opp_abbr) & (pos_matrix_df["POS_GROUP"] == p_pos)
        ]
        if not m_sub.empty:
            pos_alwd_val = float(m_sub.iloc[0][val_col])
            pos_soft_rk = int(m_sub.iloc[0][rk_col])

    if logs.empty or stat_col not in logs.columns:
        return (
            f"Not enough 2026–27 game log data yet to confirm an OVER trend for {player_name} ({stat_col} vs {line}).",
            f"Not enough 2026–27 game log data yet to confirm an UNDER trend for {player_name} ({stat_col} vs {line}).",
        )

    n_all = len(logs)
    s_avg = round(float(logs[stat_col].mean()), 1)
    l10 = logs.head(10)
    l5 = logs.head(5)
    l10_avg = round(float(l10[stat_col].mean()), 1)
    l5_avg = round(float(l5[stat_col].mean()), 1)
    s_hits = int((logs[stat_col] > line).sum())
    l10_hits = int((l10[stat_col] > line).sum())

    home_logs = logs[logs["MATCHUP"].astype(str).str.contains("vs", case=False, na=False)]
    away_logs = logs[logs["MATCHUP"].astype(str).str.contains("@", case=False, na=False)]
    home_avg = round(float(home_logs[stat_col].mean()), 1) if not home_logs.empty else s_avg
    away_avg = round(float(away_logs[stat_col].mean()), 1) if not away_logs.empty else s_avg

    over_parts = [
        f"{player_name} is averaging {l10_avg} {stat_col} over his last {len(l10)} games (L5: {l5_avg}) compared to {s_avg} across {n_all} games this season, hitting over {line} in {l10_hits}/{len(l10)} recent and {s_hits}/{n_all} overall."
    ]
    if pos_alwd_val > 0 and pos_soft_rk <= 12:
        over_parts.append(
            f"He faces a favorable spot against {opp_abbr}, which ranks #{pos_soft_rk} softest vs {p_pos} ({pos_alwd_val} {stat_col}/G allowed) with a projection of {proj_val} and {game_ctx['tempo_label'].split('(')[0].strip().lower()}."
        )
    else:
        over_parts.append(
            f"Current model projection sits at {proj_val} in {proj_min:.1f} projected minutes alongside {game_ctx['tempo_label'].split('(')[0].strip().lower()}."
        )
    if not home_logs.empty and not away_logs.empty and abs(home_avg - away_avg) >= 1.5:
        over_parts.append(f"Splits show {home_avg} {stat_col}/G at home vs {away_avg} on the road.")

    under_parts = [
        f"For an UNDER on {line}, {player_name} has a {s_avg} season average (L10: {l10_avg}, L5: {l5_avg}) and is projected at {proj_val} in {proj_min:.1f} minutes."
    ]
    if def_tough_rk <= 10 or pos_soft_rk >= 21:
        under_parts.append(
            f"{opp_abbr} presents resistance (#{def_tough_rk} toughest overall at {opp_ppg} OPP PPG; #{pos_soft_rk} softest / #{31 - pos_soft_rk} toughest vs {p_pos} at {pos_alwd_val} allowed)."
        )
    if not home_logs.empty and not away_logs.empty and abs(home_avg - away_avg) >= 1.5:
        under_parts.append(f"Home/away splits also differ ({home_avg} home vs {away_avg} away).")

    return " ".join(over_parts), " ".join(under_parts)


def compute_prop_card_stats(
    player_row: pd.Series,
    stat_col: str,
    line: float,
    side: str,
    logs: pd.DataFrame,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    proj_min: float,
) -> dict:
    """
    Computes structured hit-rate and stat-split metrics (H2H vs opponent, vs bottom-10/top-10 defenses,
    and PRA/PTS/AST/REB/MINS/FGA averages + deltas) for accurate pre-game prop evaluation.
    """
    p_name = str(player_row.get("PLAYER_NAME", "Player"))
    opp_abbr = str(def_team_row.get("TEAM_ABBR", "OPP")).upper()
    p_pos = pos_bucket(player_row.get("POSITION", "F"))
    is_over = side == "Over"

    if logs.empty or stat_col not in logs.columns:
        return {
            "h2h_hits": 0,
            "h2h_total": 0,
            "h2h_pct": 0.0,
            "opp_tier_label": f"vs {opp_abbr}",
            "opp_tier_hits": 0,
            "opp_tier_total": 0,
            "opp_tier_pct": 0.0,
            "split_table": [],
            "badges": [],
        }

    hit_s = (logs[stat_col] > line) if is_over else (logs[stat_col] < line)
    h2h_mask = logs["OPP_ABBR"].astype(str).str.upper() == opp_abbr
    h2h_total = int(h2h_mask.sum())
    h2h_hits = int(hit_s[h2h_mask].sum()) if h2h_total > 0 else 0
    h2h_pct = round((h2h_hits / h2h_total) * 100.0, 1) if h2h_total > 0 else 0.0

    # Classify opponent defense tier (#1 = softest / most allowed, #30 = toughest / least allowed)
    metric_rk_map = {
        "PTS": "PTS_ALWD_SOFT_RK",
        "REB": "REB_ALWD_SOFT_RK",
        "AST": "AST_ALWD_SOFT_RK",
        "FG3M": "3PM_ALWD_SOFT_RK",
        "PRA": "PRA_ALWD_SOFT_RK",
        "PR": "PR_ALWD_SOFT_RK",
        "PA": "PA_ALWD_SOFT_RK",
        "RA": "RA_ALWD_SOFT_RK",
    }
    rk_col = metric_rk_map.get(stat_col, "PTS_ALWD_SOFT_RK")
    opp_soft_rk = int(def_team_row.get("DEF_SOFTNESS_RK", 15))
    if not pos_matrix_df.empty:
        sub_p = pos_matrix_df[
            (pos_matrix_df["POS_GROUP"] == p_pos) & (pos_matrix_df["OPP_ABBR"] == opp_abbr)
        ]
        if not sub_p.empty and rk_col in sub_p.columns:
            opp_soft_rk = int(sub_p.iloc[0][rk_col])

    # Softest 10 defenses (ranks 1..10) vs Toughest 10 defenses (ranks 21..30)
    soft_opps = set()
    tough_opps = set()
    if not pos_matrix_df.empty:
        pos_only = pos_matrix_df[pos_matrix_df["POS_GROUP"] == p_pos]
        if not pos_only.empty and rk_col in pos_only.columns:
            soft_opps = set(pos_only[pos_only[rk_col] <= 10]["OPP_ABBR"].astype(str).str.upper().tolist())
            tough_opps = set(pos_only[pos_only[rk_col] >= 21]["OPP_ABBR"].astype(str).str.upper().tolist())

    if opp_soft_rk <= 10 and soft_opps:
        tier_mask = logs["OPP_ABBR"].astype(str).str.upper().isin(soft_opps)
        opp_tier_label = f"vs Soft/Bottom-10 Defenses vs {p_pos}"
    elif opp_soft_rk >= 21 and tough_opps:
        tier_mask = logs["OPP_ABBR"].astype(str).str.upper().isin(tough_opps)
        opp_tier_label = f"vs Tough/Top-10 Defenses vs {p_pos}"
    else:
        tier_mask = pd.Series([True] * len(logs), index=logs.index)
        opp_tier_label = f"vs Mid-Tier Defenses vs {p_pos}"

    opp_tier_total = int(tier_mask.sum())
    opp_tier_hits = int(hit_s[tier_mask].sum()) if opp_tier_total > 0 else 0
    opp_tier_pct = round((opp_tier_hits / opp_tier_total) * 100.0, 1) if opp_tier_total > 0 else 0.0

    # Key stat averages + recent/projected delta (PRA, PTS, AST, REB, MINS)
    l5 = logs.head(5)
    stat_specs = [
        ("PRA", "PRA", round(float(logs["PRA"].mean()), 1), round(float(l5["PRA"].mean()), 1)),
        ("PTS", "PTS", round(float(logs["PTS"].mean()), 1), round(float(l5["PTS"].mean()), 1)),
        ("AST", "AST", round(float(logs["AST"].mean()), 1), round(float(l5["AST"].mean()), 1)),
        ("REB", "REB", round(float(logs["REB"].mean()), 1), round(float(l5["REB"].mean()), 1)),
        ("MINS", "MIN", round(float(logs["MIN"].mean()), 1), round(float(proj_min), 1)),
    ]
    split_table = []
    for disp_k, col_k, base_v, comp_v in stat_specs:
        if col_k in logs.columns:
            diff_v = round(comp_v - base_v, 1)
            comp_lbl = "Proj" if disp_k == "MINS" else "L5 Avg"
            split_table.append({
                "Metric": disp_k,
                "Season Avg": base_v,
                comp_lbl: comp_v,
                "Diff": f"{diff_v:+.1f}",
            })

    badges = []
    if h2h_total > 0:
        badges.append(f"✓ {h2h_hits}/{h2h_total} ({h2h_pct:.0f}%) {'OVER' if is_over else 'UNDER'} vs {opp_abbr}")
    if opp_tier_total > 0:
        badges.append(f"✓ {opp_tier_hits}/{opp_tier_total} ({opp_tier_pct:.0f}%) {opp_tier_label}")

    return {
        "h2h_hits": h2h_hits,
        "h2h_total": h2h_total,
        "h2h_pct": h2h_pct,
        "opp_tier_label": opp_tier_label,
        "opp_tier_hits": opp_tier_hits,
        "opp_tier_total": opp_tier_total,
        "opp_tier_pct": opp_tier_pct,
        "split_table": split_table,
        "badges": badges,
    }


def build_supporting_analysis_card(
    player_row: pd.Series,
    stat_col: str,
    line: float,
    side: str,
    logs: pd.DataFrame,
    def_team_row: pd.Series,
    pos_matrix_df: pd.DataFrame,
    game_ctx: dict,
    proj_val: float,
    proj_min: float,
    p_pos: str,
    team_spread: float,
    out_teammates: list[str],
    opp_recent_pos_hits: list[str],
    detected_tags: list[str],
) -> str:
    """
    Builds a scout-grade multi-bullet Supporting Analysis block covering:
    1) Teammate vacancy & rotation minutes context
    2) Spread & competitive game script
    3) Conditional minute-threshold + defense-filtered hit rate (e.g., 6/7 = 85.7%)
    4) Last 2–3 games production breakdown
    5) Opponent defense vs position + recent opposing players at that position who cleared lines
    6) Similar game-total environment filter & H2H history
    """
    p_name = str(player_row.get("PLAYER_NAME", "Player"))
    team_abbr = str(player_row.get("TEAM_ABBR", "TEAM")).upper()
    opp_abbr = str(def_team_row.get("TEAM_ABBR", "OPP")).upper()
    opp_name = str(def_team_row.get("TEAM_NAME", opp_abbr))
    is_over = side == "Over"
    milestone = math.floor(line) + 1
    target_label = f"{milestone}+ {stat_col}" if is_over else f"Under {line} {stat_col}"

    pos_name_map = {"G": "guards", "F": "forwards", "C": "centers"}
    pos_plural = pos_name_map.get(p_pos, "players")

    pos_soft_rk = 15
    pos_alwd_val = 0.0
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
        m_sub = pos_matrix_df[
            (pos_matrix_df["OPP_ABBR"] == opp_abbr) & (pos_matrix_df["POS_GROUP"] == p_pos)
        ]
        if not m_sub.empty:
            pos_alwd_val = float(m_sub.iloc[0][val_col])
            pos_soft_rk = int(m_sub.iloc[0][rk_col])

    # Identify top-12 toughest defenses vs this position for this stat so we can run conditional hit-rate filters
    top12_tough_opps = set()
    if not pos_matrix_df.empty:
        metric_map_rk = {
            "PTS": "PTS_ALWD_TOUGH_RK",
            "REB": "REB_ALWD_TOUGH_RK",
            "AST": "AST_ALWD_TOUGH_RK",
            "FG3M": "3PM_ALWD_TOUGH_RK",
            "PRA": "PRA_ALWD_TOUGH_RK",
            "PR": "PR_ALWD_TOUGH_RK",
            "PA": "PA_ALWD_TOUGH_RK",
            "RA": "RA_ALWD_TOUGH_RK",
        }
        t_rk_col = metric_map_rk.get(stat_col, "PTS_ALWD_TOUGH_RK")
        sub_p = pos_matrix_df[pos_matrix_df["POS_GROUP"] == p_pos]
        if not sub_p.empty and t_rk_col in sub_p.columns:
            top12_tough_opps = set(sub_p[sub_p[t_rk_col] <= 12]["OPP_ABBR"].astype(str).str.upper().tolist())

    lines_out = [f"🎯 **{p_name} {target_label}** 🎯", "📊 **Supporting Analysis:**"]

    # 1) Minutes & Out Teammates Context
    if not logs.empty and "MIN" in logs.columns:
        l5_min = round(float(logs.head(5)["MIN"].mean()), 1)
        s_min = round(float(logs["MIN"].mean()), 1)
        if out_teammates:
            out_str = ", ".join(out_teammates[:3])
            lines_out.append(
                f"⏱️ {p_name} is projected for **{proj_min:.1f} minutes** (L5 avg: **{l5_min} MPG**, season: **{s_min} MPG**) with **{out_str}** out of the lineup."
            )
        else:
            lines_out.append(
                f"⏱️ {p_name} is averaging **{l5_min} minutes** over his last 5 games (season: **{s_min} MPG**; projected **{proj_min:.1f} MIN** tonight)."
            )

    # 2) Spread & Competitive Game Script
    sp_val = float(team_spread)
    if abs(sp_val) <= 6.5:
        role_word = "underdogs" if sp_val > 0 else ("favorites" if sp_val < 0 else "pick'em")
        lines_out.append(
            f"⚔️ With **{team_abbr}** listed at **{sp_val:+.1f}** ({role_word}), we're expecting a competitive matchup against **{opp_name}**, which helps {p_name} maintain full rotation minutes."
        )
    elif sp_val <= -11.5:
        lines_out.append(
            f"⚠️ **{team_abbr}** is a heavy **{sp_val:+.1f}** favorite against **{opp_name}**—monitor Q4 blowout bench risk if the margin stretches early."
        )
    else:
        lines_out.append(
            f"⚔️ **{team_abbr}** enters at **{sp_val:+.1f}** vs **{opp_name}** (projected game total: **{game_ctx['proj_total']}**)."
        )

    if logs.empty or stat_col not in logs.columns:
        lines_out.append("ℹ️ Insufficient 2026–27 game logs to compute conditional minute and matchup splits.")
        return "\n\n".join(lines_out)

    # 3) Conditional Minute-Threshold + Excluding Top-12 Defenses vs Position Hit Rate
    min_thresh = max(18, int(round(proj_min - 3.0)))
    cond_logs = logs[logs["MIN"] >= min_thresh].copy()
    if top12_tough_opps:
        cond_non_top12 = cond_logs[~cond_logs["OPP_ABBR"].astype(str).str.upper().isin(top12_tough_opps)]
    else:
        cond_non_top12 = cond_logs

    target_df = cond_non_top12 if len(cond_non_top12) >= 3 else cond_logs
    if not target_df.empty:
        c_hits = int(((target_df[stat_col] > line) if is_over else (target_df[stat_col] < line)).sum())
        c_tot = len(target_df)
        c_pct = (c_hits / c_tot) * 100.0
        excl_note = (
            f", excluding matchups against top-12 defenses vs {pos_plural} in {stat_col}"
            if (len(cond_non_top12) >= 3 and top12_tough_opps)
            else ""
        )
        lines_out.append(
            f"✅ When playing at least **{min_thresh} minutes**, {p_name} has recorded **{target_label}** in **{c_hits}/{c_tot} games ({c_pct:.1f}%)**{excl_note}."
        )

    # 4) Last 2–3 Games Production Breakdown
    recent_g = logs.head(3)
    if not recent_g.empty:
        rec_bullets = []
        for _, gr in recent_g.iterrows():
            rec_bullets.append(f"  • {gr['MATCHUP']} ({gr['GAME_DATE']}) — **{int(gr[stat_col])} {stat_col}** in {int(gr['MIN'])} min")
        lines_out.append("🔥 **Recent game-by-game form:**\n" + "\n".join(rec_bullets))

    # 5) Opponent Defense vs Position + Recent Opposing Players at Position
    if pos_alwd_val > 0:
        if pos_soft_rk <= 12:
            lines_out.append(
                f"🛡️ **{opp_name}** ranks **#{pos_soft_rk} softest** in the NBA against {pos_plural}, allowing **{pos_alwd_val:.1f} {stat_col}/G** to the position."
            )
        else:
            lines_out.append(
                f"🛡️ **{opp_name}** ranks **#{pos_soft_rk} softest** (#{31 - pos_soft_rk} toughest) vs {pos_plural}, allowing **{pos_alwd_val:.1f} {stat_col}/G**."
            )

    if opp_recent_pos_hits:
        bullets_opp = "\n".join([f"  • {x}" for x in opp_recent_pos_hits[:6]])
        lines_out.append(f"📋 **Recent {pos_plural.title()} vs {opp_abbr}:**\n" + bullets_opp)

    card_stats = compute_prop_card_stats(
        player_row=player_row,
        stat_col=stat_col,
        line=line,
        side=side,
        logs=logs,
        def_team_row=def_team_row,
        pos_matrix_df=pos_matrix_df,
        proj_min=proj_min,
    )
    if card_stats["badges"]:
        lines_out.append("📌 **Split & Matchup Hit Rates:** " + " | ".join(card_stats["badges"]))

    # 6) Scheme Vulnerability & H2H / Similar Game Environment Filter
    if detected_tags:
        lines_out.append(f"🎯 **Matchup Profile Tags:** {', '.join(detected_tags)}.")

    h2h_logs = logs[logs["OPP_ABBR"].astype(str).str.upper() == opp_abbr]
    if not h2h_logs.empty:
        last_h2h = h2h_logs.iloc[0]
        lines_out.append(
            f"📈 **Previous H2H vs {opp_abbr}:** Recorded **{int(last_h2h[stat_col])} {stat_col}** in {int(last_h2h['MIN'])} min on {last_h2h['GAME_DATE']}."
        )
    else:
        tot_low = int(round(game_ctx["proj_total"] - 8))
        tot_high = int(round(game_ctx["proj_total"] + 8))
        lines_out.append(
            f"📈 **Game Environment Filter:** Projected total sits around **{game_ctx['proj_total']}** (similar **{tot_low}–{tot_high}** game script) with model projection at **{proj_val} {stat_col}**."
        )

    return "\n\n".join(lines_out)



def build_ladder_table(stat_col: str, base_line: float, logs: pd.DataFrame, base_odds: float = 1.91) -> pd.DataFrame:
    step = LADDER_STEP_MAP.get(stat_col, 1.0)
    floor_line = max(0.5, base_line - step)
    rungs = [
        ("Rung 1: Safe Floor", floor_line, 1.45),
        ("Rung 2: Main Line", base_line, round(float(base_odds), 2)),
        ("Rung 3: Stretch (+1 Step)", base_line + step, 2.55),
        ("Rung 4: Ceiling (+2 Steps)", base_line + (2 * step), 4.20),
    ]
    rows = []
    for label, lv, est_odds in rungs:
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

        ev_s = compute_ev_pct(s_rate, est_odds)
        milestone = math.floor(lv) + 1
        rows.append({
            "Ladder Tier": label,
            "Target": f"{milestone}+ {stat_col} (Over {lv})",
            "Line": lv,
            "Odds": round(float(est_odds), 2),
            "Season Hit Rate": s_str,
            "Last 10 Hit Rate": l10_str,
            "Last 5 Hit Rate": l5_str,
            "EV % (Season)": f"{ev_s:+.1f}%",
            "Fair Odds (Season)": prob_to_decimal_odds(s_rate),
            "Season Rate Raw": s_rate,
            "L10 Rate Raw": l10_rate,
        })
    return pd.DataFrame(rows)


def load_bet_log() -> pd.DataFrame:
    cols = [
        "Date",
        "Matchup",
        "Player",
        "Team",
        "Market",
        "Side",
        "Line",
        "Closing_Line",
        "Odds",
        "Stake",
        "Model_Prob",
        "Grade",
        "Result",
    ]
    if not os.path.exists(BET_LOG_FILE):
        return pd.DataFrame(columns=cols)
    try:
        df = pd.read_csv(BET_LOG_FILE)
        for c in cols:
            if c not in df.columns:
                df[c] = None
        return df[cols]
    except Exception:
        return pd.DataFrame(columns=cols)


def append_bet_log(row_dict: dict) -> None:
    df = load_bet_log()
    new_df = pd.DataFrame([row_dict])
    out = pd.concat([df, new_df], ignore_index=True)
    out.to_csv(BET_LOG_FILE, index=False)


def inject_modern_dashboard_ui():
    """Applies a clean, high-contrast dark slate sports-analytics UI theme without altering functionality."""
    st.markdown(
        """
        <style>
        /* Main canvas & typography */
        .stApp {
            background: radial-gradient(circle at 12% 8%, #131c2e 0%, #0b0f19 52%, #080b12 100%);
            color: #e2e8f0;
        }
        [data-testid="stSidebar"] {
            background: linear-gradient(180deg, #0f1624 0%, #0a0e17 100%);
            border-right: 1px solid rgba(148, 163, 184, 0.14);
        }
        /* Hero banner */
        .hero-card {
            background: linear-gradient(135deg, rgba(30, 41, 59, 0.82) 0%, rgba(15, 23, 42, 0.92) 100%);
            border: 1px solid rgba(56, 189, 248, 0.25);
            border-radius: 16px;
            padding: 1.15rem 1.4rem;
            margin-bottom: 1rem;
            box-shadow: 0 10px 30px rgba(0, 0, 0, 0.35);
        }
        .hero-title {
            font-size: 1.65rem;
            font-weight: 800;
            letter-spacing: -0.02em;
            background: linear-gradient(90deg, #f8fafc 0%, #38bdf8 55%, #34d399 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin: 0 0 0.25rem 0;
        }
        .hero-sub {
            color: #94a3b8;
            font-size: 0.88rem;
            margin: 0;
        }
        .source-pill {
            display: inline-block;
            padding: 2px 9px;
            margin-right: 6px;
            margin-top: 6px;
            border-radius: 999px;
            font-size: 0.74rem;
            font-weight: 600;
            background: rgba(56, 189, 248, 0.12);
            color: #7dd3fc;
            border: 1px solid rgba(56, 189, 248, 0.28);
        }
        /* Metric cards */
        [data-testid="stMetric"] {
            background: rgba(15, 23, 42, 0.78);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 12px;
            padding: 0.75rem 0.95rem;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.22);
        }
        [data-testid="stMetricLabel"] {
            color: #94a3b8 !important;
            font-size: 0.78rem !important;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }
        [data-testid="stMetricValue"] {
            color: #f8fafc !important;
            font-weight: 700 !important;
        }
        /* Tabs styling */
        .stTabs [data-baseweb="tab-list"] {
            gap: 6px;
            background: rgba(15, 23, 42, 0.65);
            padding: 6px;
            border-radius: 12px;
            border: 1px solid rgba(148, 163, 184, 0.14);
        }
        .stTabs [data-baseweb="tab"] {
            border-radius: 8px;
            padding: 8px 14px;
            font-weight: 600;
            color: #94a3b8;
        }
        .stTabs [aria-selected="true"] {
            background: linear-gradient(90deg, rgba(14, 165, 233, 0.22), rgba(16, 185, 129, 0.22)) !important;
            color: #f8fafc !important;
            border: 1px solid rgba(56, 189, 248, 0.35) !important;
        }
        /* Dataframes & expanders */
        [data-testid="stDataFrame"], [data-testid="stExpander"] {
            border-radius: 12px;
            border: 1px solid rgba(148, 163, 184, 0.16);
            overflow: hidden;
        }
        .stButton > button {
            border-radius: 10px;
            font-weight: 600;
            border: 1px solid rgba(56, 189, 248, 0.35);
            transition: all 0.15s ease;
        }
        .stButton > button:hover {
            border-color: #38bdf8;
            transform: translateY(-1px);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_app():
    inject_modern_dashboard_ui()
    st.markdown(
        """
        <div class="hero-card">
            <div class="hero-title">🏀 NBA Pre-Game Prop, Ladder & Parlay Command Center</div>
            <p class="hero-sub">Full-slate high-probability prop filter & pre-game matchup command center — surfaces only the top high-hit-rate straight picks per game.</p>
            <div>
                <span class="source-pill">ESPN Live Logs</span>
                <span class="source-pill">RotoWire Lineups & Injuries</span>
                <span class="source-pill">StatMuse Split Queries</span>
                <span class="source-pill">Odds API & CLV Tracker</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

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
        st.markdown("---")
        st.markdown("### 📡 Live Market Odds Feed")
        odds_api_key = st.text_input(
            "The-Odds-API Key (Optional)",
            value=os.environ.get("ODDS_API_KEY", ""),
            type="password",
            help="Fetches real-time sportsbook player prop main lines (e.g., 21.5 PTS Over/Under) and decimal odds.",
        )

    if away_name == home_name:
        st.warning("Select two different teams to analyze a matchup.")
        return

    away_row = team_map[away_name]
    home_row = team_map[home_name]
    game_ctx = compute_game_pace_total_context(away_row, home_row)

    with st.spinner(f"Fetching real 2026–27 game logs for all players on {away_name} and {home_name}..."):
        away_players, away_logs_map = build_team_player_summary(away_row["TEAM_ID"], away_row["TEAM_ABBR"])
        home_players, home_logs_map = build_team_player_summary(home_row["TEAM_ID"], home_row["TEAM_ABBR"])

    all_logs_map = {**away_logs_map, **home_logs_map}

    rw_lineup_map, rw_out_list, rw_status_msg = fetch_rotowire_lineups_and_minutes(
        away_row["TEAM_ABBR"], home_row["TEAM_ABBR"]
    )
    rw_out_norm = {_norm_player_name(n) for n in rw_out_list}

    default_out_away = (
        away_players[
            (away_players["INJURY"].astype(str).str.upper() == "OUT")
            | (away_players["PLAYER_NAME"].apply(_norm_player_name).isin(rw_out_norm))
        ]["PLAYER_NAME"].tolist()
        if not away_players.empty and "INJURY" in away_players.columns
        else []
    )
    default_out_home = (
        home_players[
            (home_players["INJURY"].astype(str).str.upper() == "OUT")
            | (home_players["PLAYER_NAME"].apply(_norm_player_name).isin(rw_out_norm))
        ]["PLAYER_NAME"].tolist()
        if not home_players.empty and "INJURY" in home_players.columns
        else []
    )

    with st.sidebar:
        st.markdown("### 📉 Spread & Blowout Risk")
        home_spread = st.number_input(
            f"{home_row['TEAM_ABBR']} Home Point Spread",
            min_value=-35.0,
            max_value=35.0,
            value=-4.5,
            step=0.5,
            help="Negative means Home is favored (e.g., -13.5 triggers Q4 blowout bench risk for regulars).",
        )
        if abs(home_spread) >= 11.5:
            st.warning(f"🚨 Blowout alert ({home_spread:+.1f} spread): starters/regulars face Q4 bench risk.")

        st.markdown("### 🏥 Ruled OUT & Minutes Caps")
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
            games_in_slip = [leg.get("game", "") for leg in st.session_state.parlay_legs]
            if len(games_in_slip) > len(set(games_in_slip)):
                st.warning("🚨 Correlated same-game legs! Parlays multiply vig—lean toward straight bets.")
            elif len(teams_in_slip) > len(set(teams_in_slip)):
                st.warning("⚠️ Same-team legs share shot/stat volume; verify correlation.")
            for i, leg in enumerate(st.session_state.parlay_legs):
                st.caption(f"{i + 1}. {leg['player']} {leg.get('side', 'Over')} {leg['line']} {leg['stat_col']} (@{float(leg.get('odds', 1.91)):.2f})")
            if st.button("🗑️ Clear Slip", use_container_width=True):
                st.session_state.parlay_legs = []
                st.rerun()
        else:
            st.caption("No legs added yet.")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"{away_row['TEAM_ABBR']} Record & PPG", f"{away_row['W']}-{away_row['L']} | {away_row['PTS']} PPG")
    k2.metric(f"{home_row['TEAM_ABBR']} Record & PPG", f"{home_row['W']}-{home_row['L']} | {home_row['PTS']} PPG")
    k3.metric("Game Total & Pace", f"{game_ctx['proj_total']} | #{game_ctx['avg_pace_rk']:.0f} Pace")
    k4.metric("Over Pace/Total Shift", f"{game_ctx['over_prob_adj'] * 100:+.1f}% ({game_ctx['over_mult']:.3f}x)")

    active_away = away_players[~away_players["PLAYER_NAME"].isin(out_away)].copy() if not away_players.empty else pd.DataFrame()
    active_home = home_players[~home_players["PLAYER_NAME"].isin(out_home)].copy() if not home_players.empty else pd.DataFrame()
    all_active_df = pd.concat([active_away, active_home], ignore_index=True)

    with st.sidebar:
        if not all_active_df.empty:
            with st.expander("⏱️ Set Player Minutes Cap (Return from Injury)", expanded=False):
                cap_p = st.selectbox("Player", all_active_df["PLAYER_NAME"].tolist(), key="cap_p_sel")
                cap_pid = all_active_df[all_active_df["PLAYER_NAME"] == cap_p].iloc[0]["PLAYER_ID"]
                cur_cap = float(st.session_state.minutes_caps_map.get(cap_pid, 0.0))
                new_cap = st.number_input("Max Minutes Cap (0 = None)", min_value=0.0, max_value=42.0, value=cur_cap, step=1.0, key="cap_val_inp")
                if st.button("Apply Minutes Cap", key="apply_cap_btn", use_container_width=True):
                    st.session_state.minutes_caps_map[cap_pid] = float(new_cap)
                    st.rerun()

    tab0, tab1, tab2, tab3, tab4, tab5 = st.tabs([
        "🔥 Best Picks Per Game (Full Slate)",
        "🎯 Single-Game Matchup Board",
        "🛡️ Defense / Offense Board",
        "🪜 Ladder & Parlay Builder",
        "👤 Per-Person Deep Dive",
        "📈 Bet Tracker & Calibration",
    ])

    with tab0:
        st.subheader("🔥 Today's NBA Slate — Highest-Probability Straight Picks Per Game")
        st.caption(
            "Scans every game on today's NBA slate across PTS, REB, AST, PRA, PR, PA, RA, and 3PM, "
            "filtering out low-minute (<24 MIN), blowout-risk, and negative-EV plays to surface only the top high-confidence straight picks per game."
        )

        sc_c1, sc_c2, sc_c3, sc_c4 = st.columns([1.4, 1.4, 1.4, 1.8])
        with sc_c1:
            slate_picks_per_game = st.slider("Max Top Picks Per Game", min_value=1, max_value=5, value=3, step=1, key="slate_ppg")
        with sc_c2:
            slate_min_hit = st.slider("Min Hit Likelihood (%)", min_value=55, max_value=80, value=63, step=1, key="slate_min_hit")
        with sc_c3:
            slate_min_mins = st.slider("Min Proj Minutes", min_value=18, max_value=32, value=24, step=1, key="slate_min_mins")
        with sc_c4:
            slate_markets_sel = st.multiselect(
                "Markets to Scan",
                list(PROP_STAT_MAP.values()),
                default=["PTS", "REB", "AST", "PRA", "PR", "PA", "RA", "FG3M"],
                key="slate_mkts_sel",
            )

        target_slate_dt, now_ph = get_target_slate_date_ph()
        slate_code = target_slate_dt.strftime("%Y%m%d")
        st.caption(
            f"PH Slate Cutoff: **1:00 AM PHT** (currently **{now_ph.strftime('%I:%M %p PHT')}** · querying US slate date **{target_slate_dt.strftime('%b %d, %Y')}**)"
        )
        todays_games = fetch_todays_nba_scoreboard(slate_code)
        if not todays_games:
            st.info("No active NBA slate returned from ESPN right now. Use **🎯 Single-Game Matchup Board** to analyze any custom matchup.")
        else:
            with st.spinner("Scanning all games on today's NBA slate for highest-edge straight props..."):
                pos_matrix_slate = build_league_position_allowed_matrix(teams_df)
                team_by_abbr = {str(r["TEAM_ABBR"]).upper(): r for _, r in teams_df.iterrows()}

                for g_idx, g_info in enumerate(todays_games):
                    a_abbr = g_info["away_abbr"].upper()
                    h_abbr = g_info["home_abbr"].upper()
                    a_trow = team_by_abbr.get(a_abbr)
                    h_trow = team_by_abbr.get(h_abbr)
                    if a_trow is None or h_trow is None:
                        continue

                    g_ctx = compute_game_pace_total_context(a_trow, h_trow)
                    g_spread = float(g_info.get("home_spread", 0.0))

                    a_sum, a_logs = build_team_player_summary(str(a_trow["TEAM_ID"]), a_abbr)
                    h_sum, h_logs = build_team_player_summary(str(h_trow["TEAM_ID"]), h_abbr)
                    g_logs_map = {**a_logs, **h_logs}

                    rw_g_map, rw_g_out, _ = fetch_rotowire_lineups_and_minutes(a_abbr, h_abbr)
                    rw_g_out_norm = {_norm_player_name(n) for n in rw_g_out}

                    g_out_a = (
                        a_sum[
                            (a_sum["INJURY"].astype(str).str.upper() == "OUT")
                            | (a_sum["PLAYER_NAME"].apply(_norm_player_name).isin(rw_g_out_norm))
                        ]["PLAYER_NAME"].tolist()
                        if not a_sum.empty
                        else []
                    )
                    g_out_h = (
                        h_sum[
                            (h_sum["INJURY"].astype(str).str.upper() == "OUT")
                            | (h_sum["PLAYER_NAME"].apply(_norm_player_name).isin(rw_g_out_norm))
                        ]["PLAYER_NAME"].tolist()
                        if not h_sum.empty
                        else []
                    )

                    a_act = a_sum[~a_sum["PLAYER_NAME"].isin(g_out_a)].copy() if not a_sum.empty else pd.DataFrame()
                    h_act = h_sum[~h_sum["PLAYER_NAME"].isin(g_out_h)].copy() if not h_sum.empty else pd.DataFrame()

                    ap_b, ar_b, aa_b, am_b, _ = compute_vacancy_boosts(a_sum, g_out_a)
                    hp_b, hr_b, ha_b, hm_b, _ = compute_vacancy_boosts(h_sum, g_out_h)

                    mkt_g_map, _ = fetch_live_market_player_props(
                        g_info["away_name"], g_info["home_name"], a_abbr, h_abbr, odds_api_key=odds_api_key
                    )

                    game_candidates = []
                    batches_g = [
                        (a_act, h_trow, ap_b, ar_b, aa_b, am_b, False, -g_spread, g_out_a),
                        (h_act, a_trow, hp_b, hr_b, ha_b, hm_b, True, g_spread, g_out_h),
                    ]
                    for r_df, opp_r, pb, rb, ab, mb, is_h, t_sp, out_tm in batches_g:
                        for _, pr in r_df.iterrows():
                            pid = pr["PLAYER_ID"]
                            plogs = g_logs_map.get(pid, pd.DataFrame())
                            if plogs.empty or len(plogs) < 5:
                                continue
                            rw_info = rw_g_map.get(_norm_player_name(pr["PLAYER_NAME"]), {})
                            for m_code in (slate_markets_sel or ["PTS", "REB", "AST", "PRA"]):
                                live_e = mkt_g_map.get((_norm_player_name(pr["PLAYER_NAME"]), m_code))
                                line_v = float(live_e["line"]) if live_e else smart_player_line(plogs, m_code)
                                if line_v <= 0.5 and m_code in ("PTS", "PRA", "PR", "PA"):
                                    continue
                                for side_opt in ("Over", "Under"):
                                    odds_v = (
                                        float(live_e["over_odds"] if side_opt == "Over" else live_e["under_odds"])
                                        if live_e
                                        else 1.91
                                    )
                                    ev_d = evaluate_player_line_likelihood(
                                        pr,
                                        plogs,
                                        m_code,
                                        line_v,
                                        odds_v,
                                        opp_r,
                                        pos_matrix_slate,
                                        g_ctx,
                                        pb.get(pid, 0.0),
                                        rb.get(pid, 0.0),
                                        ab.get(pid, 0.0),
                                        mb.get(pid, 0.0),
                                        side=side_opt,
                                        is_home_game=is_h,
                                        team_spread=t_sp,
                                        rotowire_proj_min=rw_info.get("rw_proj_min"),
                                        rotowire_role_tag=rw_info.get("status", ""),
                                        out_teammates=out_tm,
                                    )
                                    if (
                                        ev_d["proj_min"] >= float(slate_min_mins)
                                        and ev_d["likelihood_pct"] >= float(slate_min_hit)
                                        and ev_d["ev_pct"] > 0.0
                                        and not (ev_d.get("blowout_risk") and side_opt == "Over")
                                    ):
                                        game_candidates.append((pr, opp_r, m_code, side_opt, ev_d))

                    # Keep at most 1 best market per player in this game to avoid redundant picks
                    game_candidates.sort(key=lambda x: (x[4]["likelihood_pct"], x[4]["ev_pct"]), reverse=True)
                    dedup_picks = []
                    seen_players = set()
                    for item in game_candidates:
                        p_nm = item[0]["PLAYER_NAME"]
                        if p_nm in seen_players:
                            continue
                        seen_players.add(p_nm)
                        dedup_picks.append(item)
                        if len(dedup_picks) >= slate_picks_per_game:
                            break

                    st.markdown(
                        f"### 🏀 {g_info['away_name']} (`{a_abbr}`) @ {g_info['home_name']} (`{h_abbr}`) "
                        f"— `{g_info['status']}` • Proj Total: **{g_ctx['proj_total']}** • Spread: `{h_abbr} {g_spread:+.1f}`"
                    )
                    if dedup_picks:
                        g_table = pd.DataFrame([
                            {
                                "Player": f"{pr['PLAYER_NAME']} ({pr['TEAM_ABBR']})",
                                "Prop Pick": f"{side_o} {d['line_used']} {m_c}",
                                "Odds": f"{d['odds_used']:.2f}",
                                "Hit %": f"{d['likelihood_pct']:.1f}% ({d['grade']})",
                                "EV %": f"{d['ev_pct']:+.1f}%",
                                "Proj | Avg | L5": f"{d['proj_val']} | {d['season_avg']} | {d['l5_avg']}",
                                "Season HR": d["season_hr_str"],
                                "L10 HR": d["l10_hr_str"],
                                "Why It Hits": d["one_line_reason"],
                            }
                            for pr, _, m_c, side_o, d in dedup_picks
                        ])
                        st.dataframe(g_table, use_container_width=True, hide_index=True)
                    else:
                        st.warning(
                            f"No props met the strict {slate_min_hit}%+ hit-rate & {slate_min_mins}+ min threshold for {a_abbr} @ {h_abbr} — recommended PASS."
                        )

    with tab1:
        with st.spinner("Computing league-wide positional points/rebounds/assists/3PM given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        # Controls row: quick market filter (instant without re-fetching), line/odds mode, min minutes, confidence slider
        c1, c2, c3, c4, c5 = st.columns([1.8, 1.5, 1.5, 1.5, 1.7])
        with c1:
            board_market_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="board_mkt")
        with c2:
            board_side = st.selectbox("Side", ["Over", "Under"], key="board_side")
        with c3:
            line_source_mode = st.selectbox(
                "Line & Odds Source",
                ["Live Market + Custom Override", "Auto Model Line (1.91)"],
                key="line_src_mode",
            )
        with c4:
            min_proj_mins = st.slider("Min Proj Minutes", min_value=0, max_value=36, value=20, step=1, key="min_mins_slider")
        with c5:
            min_conf_pct = st.slider("Min Confidence (%)", min_value=0, max_value=85, value=50, step=1, key="min_conf_slider")

        board_stat = PROP_STAT_MAP[board_market_label]

        # Optional compact real sportsbook line/odds editor for selected player
        if line_source_mode.startswith("Live Market") and not all_active_df.empty:
            with st.expander("📝 Enter Real Sportsbook Line & Odds for Any Player", expanded=False):
                e1, e2, e3, e4 = st.columns([2.2, 1.2, 1.2, 1.2])
                with e1:
                    edit_p_name = st.selectbox("Player", all_active_df["PLAYER_NAME"].tolist(), key="line_edit_p")
                ep_row = all_active_df[all_active_df["PLAYER_NAME"] == edit_p_name].iloc[0]
                ep_logs = all_logs_map.get(ep_row["PLAYER_ID"], pd.DataFrame())
                def_line_val = float(smart_player_line(ep_logs, board_stat))
                cache_key = f"{ep_row['PLAYER_ID']}_{board_stat}"
                saved_entry = st.session_state.book_lines_map.get(cache_key, {"line": def_line_val, "odds": 1.91, "closing_line": None})
                with e2:
                    ed_line = st.number_input("Book Line", min_value=0.5, max_value=75.0, value=float(saved_entry["line"]), step=0.5, key="ed_line_inp")
                with e3:
                    ed_odds = st.number_input("Decimal Odds", min_value=1.01, max_value=50.0, value=float(saved_entry["odds"]), step=0.01, format="%.2f", key="ed_odds_inp")
                with e4:
                    ed_close = st.number_input("Closing Line (Opt)", min_value=0.0, max_value=75.0, value=float(saved_entry["closing_line"] or 0.0), step=0.5, key="ed_close_inp")
                if st.button("💾 Save Line & Odds", key="save_book_line_btn"):
                    st.session_state.book_lines_map[cache_key] = {
                        "line": float(ed_line),
                        "odds": round(float(ed_odds), 2),
                        "closing_line": float(ed_close) if ed_close > 0 else None,
                    }
                    st.success(f"Saved {edit_p_name} {board_stat}: Line {ed_line} @ {float(ed_odds):.2f}")

        away_pts_b, away_reb_b, away_ast_b, away_min_b, _ = compute_vacancy_boosts(away_players, out_away)
        home_pts_b, home_reb_b, home_ast_b, home_min_b, _ = compute_vacancy_boosts(home_players, out_home)

        eval_batches = [
            (active_away, home_row, away_pts_b, away_reb_b, away_ast_b, away_min_b, False, -float(home_spread)),
            (active_home, away_row, home_pts_b, home_reb_b, home_ast_b, home_min_b, True, float(home_spread)),
        ]

        live_market_map, live_market_status = fetch_live_market_player_props(
            away_name,
            home_name,
            away_row["TEAM_ABBR"],
            home_row["TEAM_ABBR"],
            odds_api_key=odds_api_key,
        )
        st.caption(f"{rw_status_msg} • {live_market_status}")

        # Build recent opposing player logs by position against Home & Away defenses from current matchup rosters
        def get_recent_opp_pos_hits(def_abbr: str, opp_roster: pd.DataFrame, pos_grp: str, stat_c: str) -> list[str]:
            hits_txt = []
            for _, op_r in opp_roster.iterrows():
                if pos_bucket(op_r["POSITION"]) != pos_grp:
                    continue
                op_logs = all_logs_map.get(op_r["PLAYER_ID"], pd.DataFrame())
                if op_logs.empty or stat_c not in op_logs.columns:
                    continue
                vs_def = op_logs[op_logs["OPP_ABBR"].astype(str).str.upper() == def_abbr.upper()]
                for _, vr in vs_def.head(2).iterrows():
                    hits_txt.append(f"{op_r['PLAYER_NAME']} — **{int(vr[stat_c])} {stat_c}** ({vr['GAME_DATE']})")
            return hits_txt

        all_evaluated = []
        for roster_df, opp_def_row, pts_b, reb_b, ast_b, min_b, is_home_flag, t_spread in eval_batches:
            team_out_list = out_home if is_home_flag else out_away
            opp_roster_ref = away_players if is_home_flag else home_players
            for _, p_row in roster_df.iterrows():
                pid = p_row["PLAYER_ID"]
                p_logs = all_logs_map.get(pid, pd.DataFrame())
                auto_l = smart_player_line(p_logs, board_stat)
                saved = st.session_state.book_lines_map.get(f"{pid}_{board_stat}")
                live_entry = live_market_map.get((_norm_player_name(p_row["PLAYER_NAME"]), board_stat))

                if line_source_mode.startswith("Live Market") and saved:
                    p_line = float(saved["line"])
                    p_odds = float(saved["odds"])
                elif line_source_mode.startswith("Live Market") and live_entry:
                    p_line = float(live_entry["line"])
                    p_odds = float(live_entry["over_odds"] if board_side == "Over" else live_entry["under_odds"])
                else:
                    p_line = auto_l
                    p_odds = 1.91

                rw_p_info = rw_lineup_map.get(_norm_player_name(p_row["PLAYER_NAME"]), {})
                recent_opp_hits = get_recent_opp_pos_hits(
                    opp_def_row["TEAM_ABBR"], opp_roster_ref, pos_bucket(p_row["POSITION"]), board_stat
                )
                res = evaluate_player_line_likelihood(
                    p_row,
                    p_logs,
                    board_stat,
                    p_line,
                    p_odds,
                    opp_def_row,
                    pos_matrix_df,
                    game_ctx,
                    pts_b.get(pid, 0.0),
                    reb_b.get(pid, 0.0),
                    ast_b.get(pid, 0.0),
                    min_b.get(pid, 0.0),
                    side=board_side,
                    is_home_game=is_home_flag,
                    team_spread=t_spread,
                    minutes_cap=float(st.session_state.minutes_caps_map.get(pid, 0.0)),
                    rotowire_proj_min=rw_p_info.get("rw_proj_min"),
                    rotowire_role_tag=rw_p_info.get("status", ""),
                    out_teammates=team_out_list,
                    opp_recent_pos_hits=recent_opp_hits,
                )
                all_evaluated.append((p_row, opp_def_row, res))

        # Apply minimum minutes & confidence slider filters
        filtered_eval = [
            (pr, odr, d)
            for (pr, odr, d) in all_evaluated
            if d["proj_min"] >= float(min_proj_mins) and d["likelihood_pct"] >= float(min_conf_pct)
        ]

        # ---------------- TOP 5 PICKS PANEL ----------------
        st.subheader("🏆 Top 5 Picks (Sorted by Hit Likelihood & Edge)")
        favorable_pool = [
            item for item in (filtered_eval if filtered_eval else all_evaluated)
            if "FADE" not in item[2]["verdict"] and item[2]["ev_pct"] > 0
        ]
        top5_candidates = sorted(
            favorable_pool,
            key=lambda item: (item[2]["ev_pct"], item[2]["likelihood_pct"]),
            reverse=True,
        )[:5]

        if top5_candidates:
            top5_df = pd.DataFrame([
                {
                    "Player": f"{pr['PLAYER_NAME']} ({pr['TEAM_ABBR']})" + (" ⚠️<20m" if d["low_min_flag"] else ""),
                    "Side": board_side,
                    "Line": d["line_used"],
                    "Odds": f"{d['odds_used']:.2f}",
                    "Hit %": f"{d['likelihood_pct']:.1f}% ({d['grade']})",
                    "Edge": f"{d['edge_pct']:+.1f}%",
                    "EV": f"{d['ev_pct']:+.1f}%",
                    "Reason": d["one_line_reason"],
                }
                for pr, _, d in top5_candidates
            ])
            st.dataframe(top5_df, use_container_width=True, hide_index=True)
        else:
            st.info("No players match the current minimum minutes and confidence filters.")

        # Balanced Side-by-Side Away vs Home Best Matchup Edges
        pool_both = filtered_eval if filtered_eval else all_evaluated
        away_best = sorted(
            [x for x in pool_both if x[0]["TEAM_ABBR"] == away_row["TEAM_ABBR"]],
            key=lambda item: (item[2]["ev_pct"], item[2]["likelihood_pct"]),
            reverse=True,
        )[:3]
        home_best = sorted(
            [x for x in pool_both if x[0]["TEAM_ABBR"] == home_row["TEAM_ABBR"]],
            key=lambda item: (item[2]["ev_pct"], item[2]["likelihood_pct"]),
            reverse=True,
        )[:3]
        if away_best or home_best:
            st.markdown("#### ⚖️ Best Matchup Edges by Team (Away vs Home)")
            sc_away, sc_home = st.columns(2)
            with sc_away:
                st.caption(f"✈️ **{away_name} (`{away_row['TEAM_ABBR']}`)** vs `{home_row['TEAM_ABBR']}` Defense")
                if away_best:
                    st.dataframe(
                        pd.DataFrame([
                            {
                                "Player": pr["PLAYER_NAME"],
                                "Line": f"{board_side} {d['line_used']}",
                                "Hit %": f"{d['likelihood_pct']:.1f}% ({d['grade']})",
                                "EV": f"{d['ev_pct']:+.1f}%",
                                "Matchup": f"#{d['pos_soft_rk']} soft vs {pos_bucket(pr['POSITION'])}",
                            }
                            for pr, _, d in away_best
                        ]),
                        use_container_width=True,
                        hide_index=True,
                    )
            with sc_home:
                st.caption(f"🏠 **{home_name} (`{home_row['TEAM_ABBR']}`)** vs `{away_row['TEAM_ABBR']}` Defense")
                if home_best:
                    st.dataframe(
                        pd.DataFrame([
                            {
                                "Player": pr["PLAYER_NAME"],
                                "Line": f"{board_side} {d['line_used']}",
                                "Hit %": f"{d['likelihood_pct']:.1f}% ({d['grade']})",
                                "EV": f"{d['ev_pct']:+.1f}%",
                                "Matchup": f"#{d['pos_soft_rk']} soft vs {pos_bucket(pr['POSITION'])}",
                            }
                            for pr, _, d in home_best
                        ]),
                        use_container_width=True,
                        hide_index=True,
                    )

        # ---------------- MAIN BOARD (VERDICT FIRST) ----------------
        st.markdown("---")
        b_hdr1, b_hdr2 = st.columns([2.5, 1.5])
        with b_hdr1:
            st.subheader(f"📊 Active Props Board — {board_side} {board_stat}")
        with b_hdr2:
            hide_blowout_risk = st.checkbox("Hide Blowout-Risk Regulars (Spread ≥11.5)", value=False, key="hide_blowout_cb")

        board_rows = []
        for pr, odr, d in sorted(filtered_eval, key=lambda x: x[2]["likelihood_pct"], reverse=True):
            if hide_blowout_risk and d.get("blowout_risk") and d["proj_min"] >= 22.0:
                continue
            flags = []
            if d["low_min_flag"]:
                flags.append("⚠️<20m")
            if d.get("blowout_risk"):
                flags.append("🚨Blowout")
            if d.get("is_b2b"):
                flags.append("🔋B2B")
            venue_lbl = "H" if pr["TEAM_ABBR"] == home_row["TEAM_ABBR"] else "A"
            board_rows.append({
                "Verdict": d["verdict"],
                "Player": pr["PLAYER_NAME"],
                "Team": f"{pr['TEAM_ABBR']} vs {odr['TEAM_ABBR']}",
                "Pos": f"{pr['POSITION']} ({pos_bucket(pr['POSITION'])})",
                "Proj Min": f"{d['proj_min']:.1f}",
                "Flags": " ".join(flags) if flags else "OK",
                "Side": board_side,
                "Line": d["line_used"],
                "Odds": f"{d['odds_used']:.2f}",
                "Hit %": d["likelihood_pct"],
                "EV %": f"{d['ev_pct']:+.1f}%",
                "Grade": d["grade"],
                "Avg | Med | Proj": f"{d['season_avg']} | {d['median_val']} | {d['proj_val']}",
                "Floor–Ceil (P25–75)": f"{d['floor_p25']}–{d['ceil_p75']}",
                "L5 Δ | Split": f"{d['l5_delta']:+.1f} | {venue_lbl}:{d['split_avg']}",
                "Pos vs Lg": f"#{d['pos_soft_rk']} ({d['pos_rel_pct']:+.0f}%)",
                "Season HR": d["season_hr_str"],
                "L10 HR": d["l10_hr_str"],
            })

        if board_rows:
            board_df = pd.DataFrame(board_rows)
            st.dataframe(
                board_df,
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Hit %": st.column_config.ProgressColumn(
                        "Hit %", min_value=0, max_value=100, format="%.1f%%"
                    )
                },
            )
        else:
            st.warning("No active players pass your current filters. Lower Min Proj Minutes or Min Confidence (%) to view more.")

        # ---------------- SINGLE-PLAYER OVER / UNDER REASONING SELECTOR ----------------
        eval_lookup = {pr["PLAYER_NAME"]: (pr, odr, d) for pr, odr, d in (filtered_eval if filtered_eval else all_evaluated)}
        if eval_lookup:
            st.markdown("#### 🔍 Player Over / Under Reasoning")
            sel_reason_player = st.selectbox(
                "Select a player from the board to read full Over & Under reasoning:",
                list(eval_lookup.keys()),
                key="board_reason_player_sel",
            )
            r_pr, r_odr, r_d = eval_lookup[sel_reason_player]
            st.caption(
                f"**{r_pr['PLAYER_NAME']}** (`{r_pr['TEAM_ABBR']}` vs `{r_odr['TEAM_ABBR']}`) • Verdict: **{r_d['verdict']}** • Line: **{r_d['line_used']} {board_stat}** @ `{r_d['odds_used']:.2f}` • Hit %: **{r_d['likelihood_pct']:.1f}% ({r_d['grade']})** • EV: **{r_d['ev_pct']:+.1f}%**"
            )
            st.success(r_d["supporting_analysis"])
            if r_d.get("card_stats", {}).get("split_table"):
                st.dataframe(pd.DataFrame(r_d["card_stats"]["split_table"]), use_container_width=True, hide_index=True)
            rc1, rc2 = st.columns(2)
            with rc1:
                st.info(f"**Why Bet Over ({board_stat} {r_d['line_used']}):**\n\n{r_d['over_desc']}")
            with rc2:
                st.warning(f"**Why Bet Under ({board_stat} {r_d['line_used']}):**\n\n{r_d['under_desc']}")
            sm_info = fetch_statmuse_player_snapshot(r_pr["PLAYER_NAME"], r_odr["TEAM_ABBR"], board_stat)
            if sm_info.get("summary"):
                st.caption(f"📊 **StatMuse Snapshot:** {sm_info['summary']}")
            st.markdown(
                f"🔗 **Verify on StatMuse & RotoWire:** [StatMuse Season Stats]({sm_info['season_url']}) • "
                f"[StatMuse {board_stat} Gamelog]({sm_info['gamelog_url']}) • "
                f"[StatMuse vs {r_odr['TEAM_ABBR']}]({sm_info['vs_opp_url']}) • "
                f"[RotoWire NBA Lineups](https://www.rotowire.com/basketball/nba-lineups.php)"
            )

        # ---------------- COLLAPSIBLE WEAKNESSES & BEST POSITION BY STAT ----------------
        st.markdown("---")
        show_weaknesses = st.toggle("🚨 Show Team Weaknesses & Best Position by Stat (Collapsed by default)", value=False, key="toggle_weaknesses")
        if show_weaknesses:
            wk1, wk2 = st.columns(2)
            with wk1:
                h_tags, h_weaknesses = infer_team_tendencies_from_stats(home_row, pos_matrix_df)
                st.markdown(f"#### 🛡️ {home_name} (`{home_row['TEAM_ABBR']}`) Weaknesses")
                st.caption(f"Tags: {', '.join(h_tags) if h_tags else 'Balanced / Tough ESPN Profile'}")
                for w_txt in h_weaknesses:
                    st.markdown(f"* {w_txt}")
                st.markdown(f"**🎯 Best Position vs `{home_row['TEAM_ABBR']}` (For {away_row['TEAM_ABBR']}):**")
                st.dataframe(best_position_by_stat_against_opp(home_row, pos_matrix_df), use_container_width=True, hide_index=True)

            with wk2:
                a_tags, a_weaknesses = infer_team_tendencies_from_stats(away_row, pos_matrix_df)
                st.markdown(f"#### 🛡️ {away_name} (`{away_row['TEAM_ABBR']}`) Weaknesses")
                st.caption(f"Tags: {', '.join(a_tags) if a_tags else 'Balanced / Tough ESPN Profile'}")
                for w_txt in a_weaknesses:
                    st.markdown(f"* {w_txt}")
                st.markdown(f"**🎯 Best Position vs `{away_row['TEAM_ABBR']}` (For {home_row['TEAM_ABBR']}):**")
                st.dataframe(best_position_by_stat_against_opp(away_row, pos_matrix_df), use_container_width=True, hide_index=True)

    with tab2:
        with st.spinner("Computing league-wide positional points/rebounds/assists given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("🛡️ Defense & Offense Rankings")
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
        st.subheader("🪜 Multi-Rung Ladder & Parlay Builder (Straight Bets Recommended)")
        st.caption("Parlays multiply bookmaker vig—use straight bets as your core and treat parlays as low-stake upside.")
        if all_active_df.empty:
            st.warning("No active players available.")
        else:
            active_names = all_active_df["PLAYER_NAME"].tolist()
            l1, l2, l3, l4 = st.columns([2, 2, 1, 1])
            with l1:
                lad_p_name = st.selectbox("Select Player", active_names, key="lad_p")
            with l2:
                lad_m_label = st.selectbox("Select Market", list(PROP_STAT_MAP.keys()), key="lad_m")

            p_info = all_active_df[all_active_df["PLAYER_NAME"] == lad_p_name].iloc[0]
            l_stat = PROP_STAT_MAP[lad_m_label]
            p_logs = all_logs_map.get(p_info["PLAYER_ID"], pd.DataFrame())
            auto_lad_line = smart_player_line(p_logs, l_stat)
            saved_l = st.session_state.book_lines_map.get(f"{p_info['PLAYER_ID']}_{l_stat}", {})

            with l3:
                lad_base = st.number_input(
                    "Base Line",
                    min_value=0.5,
                    max_value=75.0,
                    value=float(saved_l.get("line", auto_lad_line)),
                    step=0.5,
                    key=f"lad_b_{p_info['PLAYER_ID']}_{l_stat}",
                )
            with l4:
                lad_odds = st.number_input(
                    "Base Odds",
                    min_value=1.01,
                    max_value=50.0,
                    value=float(saved_l.get("odds", 1.91)),
                    step=0.01,
                    format="%.2f",
                    key=f"lad_o_{p_info['PLAYER_ID']}_{l_stat}",
                )

            lad_table = build_ladder_table(l_stat, lad_base, p_logs, base_odds=lad_odds)

            st.dataframe(
                lad_table[["Ladder Tier", "Target", "Odds", "Season Hit Rate", "Last 10 Hit Rate", "Last 5 Hit Rate", "EV % (Season)", "Fair Odds (Season)"]],
                use_container_width=True,
                hide_index=True,
            )

            st.markdown("**Add Rung to Parlay Slip:**")
            add_cols = st.columns(4)
            game_tag = f"{away_row['TEAM_ABBR']}@{home_row['TEAM_ABBR']}"
            for i, r in lad_table.iterrows():
                with add_cols[i]:
                    if st.button(f"➕ {r['Target']}", key=f"btn_{i}_{p_info['PLAYER_ID']}_{l_stat}_{r['Line']}", use_container_width=True):
                        st.session_state.parlay_legs.append({
                            "player": lad_p_name,
                            "team": p_info["TEAM_ABBR"],
                            "game": game_tag,
                            "side": "Over",
                            "stat_col": l_stat,
                            "line": float(r["Line"]),
                            "odds": round(float(r["Odds"]), 2),
                            "target_label": r["Target"],
                            "season_rate": float(r["Season Rate Raw"]),
                            "l10_rate": float(r["L10 Rate Raw"]),
                            "season_str": r["Season Hit Rate"],
                            "l10_str": r["Last 10 Hit Rate"],
                        })
                        st.rerun()

        st.markdown("---")
        st.subheader("🎟️ Parlay Slip Hit-Rate & Combined EV")
        if not st.session_state.parlay_legs:
            st.info("No legs in your slip yet.")
        else:
            games_in_slip = [leg.get("game", "") for leg in st.session_state.parlay_legs]
            teams_in_slip = [leg["team"] for leg in st.session_state.parlay_legs]
            if len(games_in_slip) > len(set(games_in_slip)):
                st.error("🚨 **Same-Game Correlation Warning:** Multiple legs come from the same game. Correlated outcomes and multiplied bookmaker vig reduce true parlay value—consider playing these as straight bets.")
            elif len(teams_in_slip) > len(set(teams_in_slip)):
                st.warning("⚠️ **Same-Team Warning:** Multiple legs from the same team share usage/possessions.")

            st.dataframe(
                pd.DataFrame([
                    {
                        "Leg": idx + 1,
                        "Player": leg["player"],
                        "Team": leg["team"],
                        "Game": leg.get("game", ""),
                        "Pick": leg["target_label"],
                        "Odds": f"{float(leg.get('odds', 1.91)):.2f}",
                        "Season HR": leg["season_str"],
                        "L10 HR": leg["l10_str"],
                    }
                    for idx, leg in enumerate(st.session_state.parlay_legs)
                ]),
                use_container_width=True,
                hide_index=True,
            )

            c_s = 1.0
            c_10 = 1.0
            c_dec = 1.0
            for leg in st.session_state.parlay_legs:
                c_s *= leg["season_rate"]
                c_10 *= leg["l10_rate"]
                c_dec *= max(1.01, float(leg.get("odds", 1.91)))

            combined_ev_pct = round(((c_s * (c_dec - 1.0)) - (1.0 - c_s)) * 100.0, 2)
            combined_dec_odds = f"{c_dec:.2f}"

            pm1, pm2, pm3, pm4 = st.columns(4)
            pm1.metric("Combined Hit Rate (Season)", f"{c_s * 100:.1f}%")
            pm2.metric("Combined Hit Rate (Last 10)", f"{c_10 * 100:.1f}%")
            pm3.metric("Parlay Odds", combined_dec_odds)
            pm4.metric("Combined EV % (Season)", f"{combined_ev_pct:+.1f}%")

    with tab4:
        with st.spinner("Computing league-wide positional points/rebounds/assists given up from ESPN..."):
            pos_matrix_df = build_league_position_allowed_matrix(teams_df)

        st.subheader("👤 Per-Person Deep Dive & Why")
        if all_active_df.empty:
            st.warning("No active players available.")
        else:
            s1, s2, s3, s4 = st.columns([2, 1.8, 1, 1])
            with s1:
                person_name = st.selectbox("Pick Player", all_active_df["PLAYER_NAME"].tolist(), key="person_sel")
            with s2:
                person_mkt_label = st.selectbox("Prop Market", list(PROP_STAT_MAP.keys()), key="person_mkt")

            p_row = all_active_df[all_active_df["PLAYER_NAME"] == person_name].iloc[0]
            p_stat = PROP_STAT_MAP[person_mkt_label]
            p_logs = all_logs_map.get(p_row["PLAYER_ID"], pd.DataFrame()).copy()
            auto_p_line = smart_player_line(p_logs, p_stat)
            saved_p = st.session_state.book_lines_map.get(f"{p_row['PLAYER_ID']}_{p_stat}", {})

            with s3:
                person_line = st.number_input(
                    "Line",
                    min_value=0.5,
                    max_value=75.0,
                    value=float(saved_p.get("line", auto_p_line)),
                    step=0.5,
                    key=f"person_line_{p_row['PLAYER_ID']}_{p_stat}",
                )
            with s4:
                person_odds = st.number_input(
                    "Odds",
                    min_value=1.01,
                    max_value=50.0,
                    value=float(saved_p.get("odds", 1.91)),
                    step=0.01,
                    format="%.2f",
                    key=f"person_odds_{p_row['PLAYER_ID']}_{p_stat}",
                )

            is_away_p = p_row["TEAM_ABBR"] == away_row["TEAM_ABBR"]
            opp_row_p = home_row if is_away_p else away_row

            p_pts_b, p_reb_b, p_ast_b, p_min_b, _ = compute_vacancy_boosts(
                away_players if is_away_p else home_players,
                out_away if is_away_p else out_home,
            )
            pid_p = p_row["PLAYER_ID"]

            rw_p_detail = rw_lineup_map.get(_norm_player_name(person_name), {})
            detail = evaluate_player_line_likelihood(
                p_row,
                p_logs,
                p_stat,
                person_line,
                person_odds,
                opp_row_p,
                pos_matrix_df,
                game_ctx,
                p_pts_b.get(pid_p, 0.0),
                p_reb_b.get(pid_p, 0.0),
                p_ast_b.get(pid_p, 0.0),
                p_min_b.get(pid_p, 0.0),
                side="Over",
                is_home_game=(not is_away_p),
                team_spread=(-float(home_spread) if is_away_p else float(home_spread)),
                minutes_cap=float(st.session_state.minutes_caps_map.get(pid_p, 0.0)),
                rotowire_proj_min=rw_p_detail.get("rw_proj_min"),
                rotowire_role_tag=rw_p_detail.get("status", ""),
                out_teammates=(out_away if is_away_p else out_home),
            )

            st.markdown(
                f"### {person_name} (`{p_row['TEAM_ABBR']}` • `{p_row['POSITION']}` • `{detail['archetype']}`) — {detail['verdict']} ({detail['likelihood_pct']}% | Grade `{detail['grade']}` | EV `{detail['ev_pct']:+.1f}%`)"
            )
            st.success(detail["supporting_analysis"])
            if detail.get("card_stats", {}).get("split_table"):
                st.dataframe(pd.DataFrame(detail["card_stats"]["split_table"]), use_container_width=True, hide_index=True)
            for b in detail["why_bullets"]:
                st.markdown(f"* {b}")
            ou_c1, ou_c2 = st.columns(2)
            with ou_c1:
                st.info(f"**Why Bet Over ({p_stat} {person_line}):** {detail['over_desc']}")
            with ou_c2:
                st.warning(f"**Why Bet Under ({p_stat} {person_line}):** {detail['under_desc']}")
            sm_p = fetch_statmuse_player_snapshot(person_name, opp_row_p["TEAM_ABBR"], p_stat)
            if sm_p.get("summary"):
                st.caption(f"📊 **StatMuse Snapshot:** {sm_p['summary']}")
            st.markdown(
                f"🔗 **External Verification:** [StatMuse Season Stats]({sm_p['season_url']}) • "
                f"[StatMuse {p_stat} Gamelog]({sm_p['gamelog_url']}) • "
                f"[StatMuse vs {opp_row_p['TEAM_ABBR']}]({sm_p['vs_opp_url']}) • "
                f"[RotoWire Daily Lineups](https://www.rotowire.com/basketball/nba-lineups.php)"
            )

            m1, m2, m3, m4, m5 = st.columns(5)
            m1.metric("Beat-Line Likelihood", f"{detail['likelihood_pct']}%")
            m2.metric("Expected Value (EV)", f"{detail['ev_pct']:+.1f}%")
            m3.metric("Proj Minutes", f"{detail['proj_min']:.1f}" + (" ⚠️" if detail["low_min_flag"] else ""))
            m4.metric(f"H2H vs {opp_row_p['TEAM_ABBR']}", detail["h2h_str"])
            m5.metric(f"{p_stat} Avg | Med | L5", f"{detail['season_avg']} | {detail['median_val']} | {detail['l5_avg']}")

            if not p_logs.empty and p_stat in p_logs.columns:
                p_logs["Result"] = p_logs[p_stat].apply(lambda v: "✅ HIT OVER" if v > person_line else "❌ MISSED")
                base_cols = ["GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "PRA"]
                extra_cols = [p_stat] if p_stat not in base_cols else []
                st.dataframe(p_logs[base_cols + extra_cols + ["Result"]], use_container_width=True, hide_index=True)

    with tab5:
        st.subheader("📈 Bet Log, ROI by Grade & Closing Line Value (CLV)")
        st.caption("Track picks, results, ROI by grade (A, A-, B+, etc.), and CLV to verify calibration.")

        with st.form("add_bet_form"):
            b1, b2, b3, b4, b5 = st.columns([2, 1.2, 1, 1, 1.2])
            with b1:
                log_player = st.selectbox("Player", all_active_df["PLAYER_NAME"].tolist() if not all_active_df.empty else ["Custom Player"])
            with b2:
                log_market = st.selectbox("Market", list(PROP_STAT_MAP.values()))
            with b3:
                log_side = st.selectbox("Side", ["Over", "Under"])
            with b4:
                log_line = st.number_input("Bet Line", min_value=0.5, max_value=75.0, value=19.5, step=0.5)
            with b5:
                log_close = st.number_input("Closing Line (0 if N/A)", min_value=0.0, max_value=75.0, value=0.0, step=0.5)

            b6, b7, b8, b9, b10 = st.columns([1.1, 1.1, 1.2, 1.2, 1.4])
            with b6:
                log_odds = st.number_input("Decimal Odds", min_value=1.01, max_value=50.0, value=1.91, step=0.01, format="%.2f")
            with b7:
                log_stake = st.number_input("Stake ($)", min_value=1.0, max_value=10000.0, value=10.0, step=1.0)
            with b8:
                log_prob = st.number_input("Model Prob (%)", min_value=1.0, max_value=99.0, value=60.0, step=0.5)
            with b9:
                log_grade = st.selectbox("Grade", ["A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D"])
            with b10:
                log_result = st.selectbox("Result", ["Pending", "Win", "Loss", "Push"])

            submitted = st.form_submit_button("➕ Log Bet")
            if submitted:
                p_team_abbr = ""
                if not all_active_df.empty and log_player in all_active_df["PLAYER_NAME"].values:
                    p_team_abbr = str(all_active_df[all_active_df["PLAYER_NAME"] == log_player].iloc[0]["TEAM_ABBR"])
                append_bet_log({
                    "Date": pd.Timestamp.now().strftime("%Y-%m-%d"),
                    "Matchup": f"{away_row['TEAM_ABBR']}@{home_row['TEAM_ABBR']}",
                    "Player": log_player,
                    "Team": p_team_abbr,
                    "Market": log_market,
                    "Side": log_side,
                    "Line": float(log_line),
                    "Closing_Line": float(log_close) if log_close > 0 else None,
                    "Odds": round(float(log_odds), 2),
                    "Stake": float(log_stake),
                    "Model_Prob": float(log_prob),
                    "Grade": log_grade,
                    "Result": log_result,
                })
                st.success("Bet logged to nba_bet_tracker.csv!")
                st.rerun()

        bets_df = load_bet_log()
        if bets_df.empty:
            st.info("No logged bets yet. Add your first bet above to track ROI, hit rate by grade, and CLV.")
        else:
            def calc_pnl(r):
                res = str(r.get("Result", "Pending"))
                stake = float(r.get("Stake", 0.0) or 0.0)
                odds_v = float(r.get("Odds", 1.91) or 1.91)
                if res == "Win":
                    return round(stake * max(0.0, odds_v - 1.0), 2)
                if res == "Loss":
                    return round(-stake, 2)
                return 0.0

            def calc_clv_row(r):
                c_l = r.get("Closing_Line")
                if pd.isna(c_l) or float(c_l) <= 0:
                    return None
                return compute_clv_pct(float(r.get("Line", 0.0)), float(c_l), str(r.get("Side", "Over")))

            bets_df["PnL"] = bets_df.apply(calc_pnl, axis=1)
            bets_df["CLV_%"] = bets_df.apply(calc_clv_row, axis=1)

            settled = bets_df[bets_df["Result"].isin(["Win", "Loss", "Push"])]
            tot_stake = float(settled["Stake"].sum()) if not settled.empty else 0.0
            tot_pnl = float(settled["PnL"].sum()) if not settled.empty else 0.0
            roi_pct = (tot_pnl / tot_stake * 100.0) if tot_stake > 0 else 0.0
            avg_clv = float(bets_df["CLV_%"].dropna().mean()) if not bets_df["CLV_%"].dropna().empty else 0.0

            s_m1, s_m2, s_m3, s_m4 = st.columns(4)
            s_m1.metric("Settled Bets", str(len(settled)))
            s_m2.metric("Net P&L", f"${tot_pnl:+.2f}")
            s_m3.metric("Overall ROI", f"{roi_pct:+.1f}%")
            s_m4.metric("Avg Closing Line Value", f"{avg_clv:+.2f}%")

            if not settled.empty:
                st.markdown("#### 🎯 Hit Rate & ROI by Grade (Calibration Check)")
                grade_rows = []
                for g_val, grp in settled.groupby("Grade"):
                    w_cnt = int((grp["Result"] == "Win").sum())
                    l_cnt = int((grp["Result"] == "Loss").sum())
                    dec_cnt = max(1, w_cnt + l_cnt)
                    hr_g = (w_cnt / dec_cnt) * 100.0
                    st_g = float(grp["Stake"].sum())
                    pnl_g = float(grp["PnL"].sum())
                    roi_g = (pnl_g / st_g * 100.0) if st_g > 0 else 0.0
                    avg_pred_g = float(pd.to_numeric(grp["Model_Prob"], errors="coerce").mean())
                    grade_rows.append({
                        "Grade": g_val,
                        "Record (W-L)": f"{w_cnt}-{l_cnt}",
                        "Actual Hit %": f"{hr_g:.1f}%",
                        "Avg Pred %": f"{avg_pred_g:.1f}%",
                        "ROI %": f"{roi_g:+.1f}%",
                        "Net P&L": f"${pnl_g:+.2f}",
                    })
                st.dataframe(pd.DataFrame(grade_rows), use_container_width=True, hide_index=True)

                st.markdown("#### 📊 Hit Rate & ROI by Stat Market & Side (PTS / REB / AST / PRA / 3PM)")
                mkt_rows = []
                for (mkt_v, side_v), grp in settled.groupby(["Market", "Side"]):
                    w_cnt = int((grp["Result"] == "Win").sum())
                    l_cnt = int((grp["Result"] == "Loss").sum())
                    dec_cnt = max(1, w_cnt + l_cnt)
                    hr_m = (w_cnt / dec_cnt) * 100.0
                    st_m = float(grp["Stake"].sum())
                    pnl_m = float(grp["PnL"].sum())
                    roi_m = (pnl_m / st_m * 100.0) if st_m > 0 else 0.0
                    avg_clv_m = float(grp["CLV_%"].dropna().mean()) if not grp["CLV_%"].dropna().empty else 0.0
                    mkt_rows.append({
                        "Market": mkt_v,
                        "Side": side_v,
                        "Record (W-L)": f"{w_cnt}-{l_cnt}",
                        "Hit %": f"{hr_m:.1f}%",
                        "ROI %": f"{roi_m:+.1f}%",
                        "Avg CLV %": f"{avg_clv_m:+.2f}%",
                        "Net P&L": f"${pnl_m:+.2f}",
                    })
                st.dataframe(pd.DataFrame(mkt_rows), use_container_width=True, hide_index=True)

            st.markdown("#### 📋 All Logged Bets")
            st.dataframe(bets_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    render_app()