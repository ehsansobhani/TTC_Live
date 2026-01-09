# import os
# import streamlit as st
# import pydeck as pdk
# from streamlit_autorefresh import st_autorefresh

# import requests
# import pandas as pd
# from google.transit import gtfs_realtime_pb2

# TTC_VEHICLES = "https://bustime.ttc.ca/gtfsrt/vehicles"

# st.write("Running file:", os.path.abspath(__file__))  # <-- proves which file is running


# def fetch_ttc_vehicle_positions(timeout=20) -> pd.DataFrame:
#     feed = gtfs_realtime_pb2.FeedMessage()
#     r = requests.get(TTC_VEHICLES, timeout=timeout)
#     r.raise_for_status()
#     feed.ParseFromString(r.content)

#     rows = []
#     for ent in feed.entity:
#         if not ent.HasField("vehicle"):
#             continue

#         v = ent.vehicle
#         if not v.HasField("position"):
#             continue

#         pos = v.position
#         if pos.latitude == 0 or pos.longitude == 0:
#             continue

#         rows.append({
#             "vehicle_id": v.vehicle.id if v.HasField("vehicle") else None,
#             "trip_id": v.trip.trip_id if v.HasField("trip") else None,
#             "route_id": v.trip.route_id if v.HasField("trip") else None,
#             "lat": float(pos.latitude),
#             "lon": float(pos.longitude),
#             "bearing": float(pos.bearing) if pos.HasField("bearing") else None,
#             "speed": float(pos.speed) if pos.HasField("speed") else None,
#             "ts": int(v.timestamp) if v.HasField("timestamp") else None,
#         })

#     return pd.DataFrame(rows)


# st.set_page_config(layout="wide")
# st.title("Live TTC Vehicles (GTFS-Realtime)")

# st_autorefresh(interval=10_000, key="ttc_refresh")

# @st.cache_data(ttl=8)
# def get_live():
#     # extra sanity check
#     st.write("fetch_ttc_vehicle_positions is:", fetch_ttc_vehicle_positions)
#     return fetch_ttc_vehicle_positions()

# df = get_live()
# st.caption(f"Vehicles: {len(df)}")

# layer = pdk.Layer(
#     "ScatterplotLayer",
#     df,
#     get_position="[lon, lat]",
#     get_radius=35,
#     pickable=True,
# )

# deck = pdk.Deck(
#     layers=[layer],
#     initial_view_state=pdk.ViewState(
#         latitude=float(df["lat"].mean()) if len(df) else 43.66,
#         longitude=float(df["lon"].mean()) if len(df) else -79.38,
#         zoom=11,
#     ),
#     map_style="mapbox://styles/mapbox/streets-v12",
#     tooltip={"text": "Vehicle {vehicle_id}\nRoute {route_id}\nTrip {trip_id}"},
# )

# st.pydeck_chart(deck, use_container_width=True)

# with st.expander("Raw data"):
#     st.dataframe(df)


# mapbox_test.py
# Streamlit + Mapbox + Live TTC GTFS-RT:
# - Toronto basemap + optional Toronto boundary overlay
# - Filter by route (+ direction when available)
# - Delay (seconds) from TripUpdates (trip-level delay or stop-time delay fallback)
# - Headway estimate (minutes) from vehicle spacing along the dominant corridor axis (PCA-ish)

# import os
# import time
# import math
# import requests
# import numpy as np
# import pandas as pd
# import streamlit as st
# import pydeck as pdk
# from streamlit_autorefresh import st_autorefresh
# from google.transit import gtfs_realtime_pb2

# # -----------------------------
# # Config
# # -----------------------------
# TTC_VEHICLES = "https://bustime.ttc.ca/gtfsrt/vehicles"
# TTC_TRIPS = "https://bustime.ttc.ca/gtfsrt/trips"

# DEFAULT_CENTER = (43.6532, -79.3832)  # downtown Toronto
# DEFAULT_ZOOM = 11

# MAP_STYLES = {
#     "Streets": "mapbox://styles/mapbox/streets-v12",
#     "Light": "mapbox://styles/mapbox/light-v11",
#     "Dark": "mapbox://styles/mapbox/dark-v11",
#     "Satellite": "mapbox://styles/mapbox/satellite-streets-v12",
# }

# # Optional Toronto boundary GeoJSON (convenient; not required)
# TORONTO_GEOJSON_URL = "https://raw.githubusercontent.com/jasonicarter/toronto-geojson/master/toronto_neighbourhoods.geojson"


# # -----------------------------
# # GTFS-RT fetch + parse
# # -----------------------------
# def _parse_feed(url: str, timeout: int = 20) -> gtfs_realtime_pb2.FeedMessage:
#     feed = gtfs_realtime_pb2.FeedMessage()
#     r = requests.get(url, timeout=timeout)
#     r.raise_for_status()
#     feed.ParseFromString(r.content)
#     return feed


# def fetch_ttc_vehicle_positions(timeout: int = 20) -> pd.DataFrame:
#     """Vehicle positions feed -> dataframe with lat/lon + vehicle_id + trip_id + route_id + (direction_id if provided)."""
#     feed = _parse_feed(TTC_VEHICLES, timeout=timeout)

#     rows = []
#     feed_ts = int(feed.header.timestamp) if feed.header and feed.header.timestamp else None

#     for ent in feed.entity:
#         if not ent.HasField("vehicle"):
#             continue
#         v = ent.vehicle

#         if not v.HasField("position"):
#             continue
#         pos = v.position
#         if pos.latitude == 0 or pos.longitude == 0:
#             continue

#         trip_id = v.trip.trip_id if v.HasField("trip") else None
#         route_id = v.trip.route_id if v.HasField("trip") else None
#         direction_id = None
#         if v.HasField("trip") and v.trip.HasField("direction_id"):
#             direction_id = int(v.trip.direction_id)

#         ts = int(v.timestamp) if v.HasField("timestamp") and v.timestamp else feed_ts

#         rows.append(
#             {
#                 "vehicle_id": v.vehicle.id if v.HasField("vehicle") else None,
#                 "trip_id": trip_id,
#                 "route_id": route_id,
#                 "direction_id": direction_id,
#                 "lat": float(pos.latitude),
#                 "lon": float(pos.longitude),
#                 "bearing": float(pos.bearing) if pos.HasField("bearing") else None,
#                 "speed": float(pos.speed) if pos.HasField("speed") else None,
#                 "ts": ts,
#             }
#         )

#     df = pd.DataFrame(rows)
#     # normalize types
#     if len(df):
#         df["route_id"] = df["route_id"].astype("string")
#         df["trip_id"] = df["trip_id"].astype("string")
#     return df


# def fetch_ttc_trip_updates_delay(timeout: int = 20) -> pd.DataFrame:
#     """
#     TripUpdates feed -> dataframe: trip_id, route_id, direction_id, delay_s
#     delay_s preference:
#       1) trip_update.delay if present
#       2) median(stop_time_update arrival/departure delay) if present
#     """
#     feed = _parse_feed(TTC_TRIPS, timeout=timeout)

#     rows = []
#     for ent in feed.entity:
#         if not ent.HasField("trip_update"):
#             continue

#         tu = ent.trip_update

#         trip_id = tu.trip.trip_id if tu.HasField("trip") else None
#         route_id = tu.trip.route_id if tu.HasField("trip") else None
#         direction_id = None
#         if tu.HasField("trip") and tu.trip.HasField("direction_id"):
#             direction_id = int(tu.trip.direction_id)

#         delay_s = None

#         # 1) trip-level delay
#         if tu.HasField("delay"):
#             delay_s = int(tu.delay)

#         # 2) fallback: stop-time delays
#         if delay_s is None and tu.stop_time_update:
#             delays = []
#             for stu in tu.stop_time_update:
#                 if stu.HasField("arrival") and stu.arrival.HasField("delay"):
#                     delays.append(int(stu.arrival.delay))
#                 if stu.HasField("departure") and stu.departure.HasField("delay"):
#                     delays.append(int(stu.departure.delay))
#             if delays:
#                 delay_s = int(np.median(delays))

#         rows.append(
#             {
#                 "trip_id": trip_id,
#                 "route_id": route_id,
#                 "direction_id_tu": direction_id,
#                 "delay_s": delay_s,
#             }
#         )

#     df = pd.DataFrame(rows)
#     if len(df):
#         df["route_id"] = df["route_id"].astype("string")
#         df["trip_id"] = df["trip_id"].astype("string")
#     return df


# @st.cache_data(ttl=8, show_spinner=False)
# def get_live_positions() -> pd.DataFrame:
#     return fetch_ttc_vehicle_positions()


# @st.cache_data(ttl=8, show_spinner=False)
# def get_live_delays() -> pd.DataFrame:
#     return fetch_ttc_trip_updates_delay()


# @st.cache_data(ttl=24 * 3600, show_spinner=False)
# def load_toronto_geojson():
#     # Optional overlay. If it fails, we just skip it.
#     r = requests.get(TORONTO_GEOJSON_URL, timeout=30)
#     r.raise_for_status()
#     return r.json()


# # -----------------------------
# # Headway estimate (route corridor ordering)
# # -----------------------------
# def _corridor_order_score(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
#     """
#     Order vehicles along the dominant corridor axis using PCA on (lon, lat).
#     Returns a 1D score you can sort by (increasing along corridor).
#     """
#     X = np.column_stack([lon, lat]).astype(float)
#     X = X - X.mean(axis=0, keepdims=True)

#     # SVD for principal axis
#     # X ~ U S Vt ; principal axis is Vt[0]
#     try:
#         _, _, vt = np.linalg.svd(X, full_matrices=False)
#         axis = vt[0]  # shape (2,)
#     except Exception:
#         # fallback: latitude axis
#         axis = np.array([0.0, 1.0])

#     score = X @ axis
#     return score


# def add_headway_estimates(df: pd.DataFrame) -> pd.DataFrame:
#     """
#     Adds headway estimates (minutes) per (route_id, direction_id) group:
#     - estimate spacing order along corridor
#     - compute median headway from vehicle timestamps after ordering
#     Adds:
#       - corridor_pos (float)
#       - headway_min (float) for each vehicle row (same within group)
#     """
#     if df is None or df.empty:
#         return df

#     out = df.copy()

#     out["corridor_pos"] = np.nan
#     out["headway_min"] = np.nan

#     # Need timestamps to estimate headway meaningfully
#     # If missing, we can still compute corridor_pos but not headway.
#     for (route_id, direction_id), g in out.groupby(["route_id", "direction_id"], dropna=False):
#         idx = g.index

#         lat = g["lat"].to_numpy()
#         lon = g["lon"].to_numpy()
#         score = _corridor_order_score(lat, lon)
#         out.loc[idx, "corridor_pos"] = score

#         # headway: sort by corridor position then diff timestamps
#         if g["ts"].notna().sum() < 2:
#             continue

#         gg = g.copy()
#         gg["corridor_pos"] = score
#         gg = gg.sort_values("corridor_pos")

#         ts = gg["ts"].to_numpy(dtype=float)
#         ts = ts[np.isfinite(ts)]
#         if len(ts) < 2:
#             continue

#         diffs = np.diff(ts)
#         diffs = diffs[(diffs > 0) & (diffs < 60 * 60)]  # ignore nonsense gaps > 1 hour
#         if len(diffs) == 0:
#             continue

#         headway_min = float(np.median(diffs) / 60.0)
#         out.loc[idx, "headway_min"] = headway_min

#     return out


# # -----------------------------
# # Streamlit UI
# # -----------------------------
# st.set_page_config(layout="wide")
# st.title("Live TTC Vehicles (GTFS-Realtime) — Route Filter, Delay, Headway")

# # refresh
# st_autorefresh(interval=10_000, key="ttc_refresh")

# with st.sidebar:
#     st.subheader("Map")
#     style_name = st.selectbox("Basemap", list(MAP_STYLES.keys()), index=1)
#     map_style = MAP_STYLES[style_name]
#     show_boundary = st.checkbox("Overlay Toronto neighbourhood boundaries (optional)", value=False)

#     st.subheader("Filters")
#     show_only_with_trip = st.checkbox("Only vehicles with trip_id", value=True)

#     st.subheader("Metrics")
#     show_table = st.checkbox("Show table", value=True)

# # Fetch
# df_pos = get_live_positions()
# df_delay = get_live_delays()

# if df_pos.empty:
#     st.error("No vehicles returned from TTC feed right now.")
#     st.stop()

# if show_only_with_trip:
#     df_pos = df_pos[df_pos["trip_id"].notna()].copy()

# # Merge delays into positions (on trip_id)
# if not df_delay.empty:
#     df = df_pos.merge(df_delay[["trip_id", "delay_s"]], on="trip_id", how="left")
# else:
#     df = df_pos.copy()
#     df["delay_s"] = np.nan

# # Route filter options
# route_ids = sorted([r for r in df["route_id"].dropna().unique().tolist()])
# selected_route = st.selectbox("Route", ["ALL"] + route_ids)

# if selected_route != "ALL":
#     df = df[df["route_id"] == selected_route].copy()

# # Direction filter (only if we have it)
# dir_values = [d for d in sorted(df["direction_id"].dropna().unique().tolist())]
# selected_dir = None
# if dir_values:
#     selected_dir = st.selectbox("Direction", ["ALL"] + [str(int(d)) for d in dir_values])
#     if selected_dir != "ALL":
#         df = df[df["direction_id"] == int(selected_dir)].copy()

# # Compute headway estimates (route+direction groups)
# df = add_headway_estimates(df)

# # Center map
# if len(df):
#     center_lat = float(df["lat"].mean())
#     center_lon = float(df["lon"].mean())
# else:
#     center_lat, center_lon = DEFAULT_CENTER

# # Summary stats
# colA, colB, colC, colD = st.columns(4)
# colA.metric("Vehicles shown", f"{len(df)}")
# if selected_route != "ALL":
#     # show median delay + headway for the filtered set
#     md = df["delay_s"].dropna()
#     mh = df["headway_min"].dropna()
#     colB.metric("Median delay (s)", f"{int(md.median()) if len(md) else '—'}")
#     colC.metric("Median headway (min)", f"{mh.median():.1f}" if len(mh) else "—")
# else:
#     colB.metric("Routes visible", f"{df['route_id'].nunique(dropna=True)}")
#     colC.metric("Delay coverage", f"{int(df['delay_s'].notna().mean()*100)}%")
# colD.metric("Last refresh", time.strftime("%H:%M:%S"))

# # Layers
# vehicle_layer = pdk.Layer(
#     "ScatterplotLayer",
#     df,
#     get_position="[lon, lat]",
#     get_radius=35,
#     pickable=True,
# )

# layers = [vehicle_layer]

# if show_boundary:
#     try:
#         geojson = load_toronto_geojson()
#         boundary_layer = pdk.Layer(
#             "GeoJsonLayer",
#             geojson,
#             stroked=True,
#             filled=False,
#             get_line_width=60,
#             pickable=False,
#         )
#         layers.append(boundary_layer)
#     except Exception as e:
#         st.warning(f"Boundary overlay failed to load: {e}")

# # Tooltip: show friendly delay/headway
# tooltip = {
#     "text": (
#         "Vehicle {vehicle_id}\n"
#         "Route {route_id}\n"
#         "Trip {trip_id}\n"
#         "Dir {direction_id}\n"
#         "Delay (s) {delay_s}\n"
#         "Headway (min) {headway_min}"
#     )
# }

# deck = pdk.Deck(
#     layers=layers,
#     initial_view_state=pdk.ViewState(
#         latitude=center_lat,
#         longitude=center_lon,
#         zoom=DEFAULT_ZOOM if selected_route == "ALL" else 12,
#     ),
#     map_style=map_style,
#     tooltip=tooltip,
# )

# st.pydeck_chart(deck, use_container_width=True)

# if show_table:
#     # Make delay/headway nicer
#     view_df = df.copy()
#     view_df["delay_min"] = (view_df["delay_s"] / 60.0).round(2)
#     cols = [
#         "vehicle_id",
#         "route_id",
#         "direction_id",
#         "trip_id",
#         "delay_s",
#         "delay_min",
#         "headway_min",
#         "lat",
#         "lon",
#         "ts",
#     ]
#     cols = [c for c in cols if c in view_df.columns]
#     st.dataframe(view_df[cols].sort_values(["route_id", "direction_id", "vehicle_id"], na_position="last"), height=320)


# mapbox_test.py
# Streamlit + Mapbox + Live TTC GTFS-RT:
# - Toronto basemap + optional Toronto boundary overlay
# - Filter by route (+ direction when available)
# - Delay (seconds) from TripUpdates (trip-level delay or stop-time delay fallback)
# - Headway estimate (minutes) from vehicle spacing along dominant corridor axis
#
# Run:
#   pip install streamlit pydeck streamlit-autorefresh requests pandas numpy gtfs-realtime-bindings
#   streamlit run mapbox_test.py
#
# Mapbox token:
#   Put in .streamlit/config.toml:
#     [mapbox]
#     token="pk.YOUR_TOKEN"

import os
import time
import requests
import numpy as np
import pandas as pd
import streamlit as st
import pydeck as pdk
from streamlit_autorefresh import st_autorefresh
from google.transit import gtfs_realtime_pb2
from pathlib import Path


# -----------------------------
# Config
# -----------------------------
TTC_VEHICLES = "https://bustime.ttc.ca/gtfsrt/vehicles"
TTC_TRIPS = "https://bustime.ttc.ca/gtfsrt/trips"

DEFAULT_CENTER = (43.6532, -79.3832)  # Toronto
DEFAULT_ZOOM = 11

MAP_STYLES = {
    "Streets": "mapbox://styles/mapbox/streets-v12",
    "Light": "mapbox://styles/mapbox/light-v11",
    "Dark": "mapbox://styles/mapbox/dark-v11",
    "Satellite": "mapbox://styles/mapbox/satellite-streets-v12",
}

# Optional Toronto neighbourhood boundary overlay (convenience)
# TORONTO_GEOJSON_URL = "https://raw.githubusercontent.com/jasonicarter/toronto-geojson/master/toronto_neighbourhoods.geojson"

TORONTO_GEOJSON_URL = "https://raw.githubusercontent.com/jasonicarter/toronto-geojson/master/toronto_crs84.geojson"

# ---- STATIC GTFS (for plotting routes) ----
# GTFS_FOLDER = r"C:\Users\Ehsan\TTC_Live\SurfaceGTFS"  # <-- CHANGE THIS
GTFS_FOLDER = r"SurfaceGTFS"  # <-- for deploy
@st.cache_data(ttl=24*3600, show_spinner=False)
def load_static_gtfs(gtfs_folder: str):
    gtfs_path = Path(gtfs_folder)
    routes = pd.read_csv(gtfs_path / "routes.txt")
    trips  = pd.read_csv(gtfs_path / "trips.txt")
    shapes = pd.read_csv(gtfs_path / "shapes.txt")

    # normalize string ids
    for c in ["route_id"]:
        if c in routes.columns: routes[c] = routes[c].astype("string")
        if c in trips.columns:  trips[c]  = trips[c].astype("string")
    if "trip_id" in trips.columns: trips["trip_id"] = trips["trip_id"].astype("string")
    if "shape_id" in trips.columns: trips["shape_id"] = trips["shape_id"].astype("string")
    if "shape_id" in shapes.columns: shapes["shape_id"] = shapes["shape_id"].astype("string")

    return routes, trips, shapes


@st.cache_data(ttl=24*3600, show_spinner=False)
def build_route_paths(gtfs_folder: str, route_id: str):
    """
    Returns a dataframe with one (or a few) representative paths for the selected route.
    Output columns: direction_id, shape_id, path (list of [lon,lat]), name
    """
    routes, trips, shapes = load_static_gtfs(gtfs_folder)

    # pick trips for the route
    t = trips[trips["route_id"] == str(route_id)].copy()
    if t.empty:
        return pd.DataFrame(columns=["direction_id", "shape_id", "path", "name"])

    # If direction_id exists, keep it; otherwise make a single direction bucket
    if "direction_id" not in t.columns:
        t["direction_id"] = 0

    # Choose representative shape per direction: most frequent shape_id among trips
    reps = (
        t.dropna(subset=["shape_id"])
         .groupby(["direction_id", "shape_id"])
         .size()
         .reset_index(name="n")
         .sort_values(["direction_id", "n"], ascending=[True, False])
    )
    if reps.empty:
        return pd.DataFrame(columns=["direction_id", "shape_id", "path", "name"])

    reps = reps.groupby("direction_id", as_index=False).head(1)

    # route short/long name for labeling
    rrow = routes[routes["route_id"] == str(route_id)]
    rname = str(route_id)
    if not rrow.empty:
        short = rrow.iloc[0].get("route_short_name", "")
        long  = rrow.iloc[0].get("route_long_name", "")
        if pd.notna(short) and str(short).strip():
            rname = str(short).strip()
        elif pd.notna(long) and str(long).strip():
            rname = str(long).strip()

    out_rows = []
    for _, row in reps.iterrows():
        sid = str(row["shape_id"])
        did = int(row["direction_id"])

        s = shapes[shapes["shape_id"] == sid].copy()
        if s.empty:
            continue

        # order points
        if "shape_pt_sequence" in s.columns:
            s = s.sort_values("shape_pt_sequence")
        else:
            # fallback (rare)
            s = s.sort_values(["shape_pt_lat", "shape_pt_lon"])

        # IMPORTANT: PathLayer wants [lon, lat]
        path = s[["shape_pt_lon", "shape_pt_lat"]].astype(float).values.tolist()

        out_rows.append({
            "direction_id": did,
            "shape_id": sid,
            "path": path,
            "name": f"Route {rname} (dir {did})",
        })

    return pd.DataFrame(out_rows)

# -----------------------------
# GTFS-RT helpers
# -----------------------------
def _parse_feed(url: str, timeout: int = 20) -> gtfs_realtime_pb2.FeedMessage:
    feed = gtfs_realtime_pb2.FeedMessage()
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    feed.ParseFromString(r.content)
    return feed


def fetch_ttc_vehicle_positions(timeout: int = 20) -> pd.DataFrame:
    """Vehicle positions -> df with lat/lon, vehicle_id, trip_id, route_id, direction_id (if present), ts."""
    feed = _parse_feed(TTC_VEHICLES, timeout=timeout)
    feed_ts = int(feed.header.timestamp) if feed.header and feed.header.timestamp else None

    rows = []
    for ent in feed.entity:
        if not ent.HasField("vehicle"):
            continue
        v = ent.vehicle

        if not v.HasField("position"):
            continue
        pos = v.position
        if pos.latitude == 0 or pos.longitude == 0:
            continue

        trip_id = v.trip.trip_id if v.HasField("trip") else None
        route_id = v.trip.route_id if v.HasField("trip") else None

        direction_id = None
        if v.HasField("trip") and v.trip.HasField("direction_id"):
            direction_id = int(v.trip.direction_id)

        ts = int(v.timestamp) if v.HasField("timestamp") and v.timestamp else feed_ts

        rows.append(
            dict(
                vehicle_id=(v.vehicle.id if v.HasField("vehicle") else None),
                trip_id=trip_id,
                route_id=route_id,
                direction_id=direction_id,
                lat=float(pos.latitude),
                lon=float(pos.longitude),
                bearing=(float(pos.bearing) if pos.HasField("bearing") else None),
                speed=(float(pos.speed) if pos.HasField("speed") else None),
                ts=ts,
            )
        )

    df = pd.DataFrame(rows)
    if len(df):
        df["route_id"] = df["route_id"].astype("string")
        df["trip_id"] = df["trip_id"].astype("string")
    return df


def fetch_ttc_trip_updates_delay(timeout: int = 20) -> pd.DataFrame:
    """
    TripUpdates -> df with trip_id, route_id, direction_id_tu, delay_s.
    delay_s preference:
      1) trip_update.delay (if present)
      2) median stop-time arrival/departure delay (if present)
    """
    feed = _parse_feed(TTC_TRIPS, timeout=timeout)

    rows = []
    for ent in feed.entity:
        if not ent.HasField("trip_update"):
            continue

        tu = ent.trip_update

        trip_id = tu.trip.trip_id if tu.HasField("trip") else None
        route_id = tu.trip.route_id if tu.HasField("trip") else None

        direction_id = None
        if tu.HasField("trip") and tu.trip.HasField("direction_id"):
            direction_id = int(tu.trip.direction_id)

        delay_s = None

        if tu.HasField("delay"):
            delay_s = int(tu.delay)
        else:
            # fallback: stop_time_update delays
            delays = []
            for stu in tu.stop_time_update:
                if stu.HasField("arrival") and stu.arrival.HasField("delay"):
                    delays.append(int(stu.arrival.delay))
                if stu.HasField("departure") and stu.departure.HasField("delay"):
                    delays.append(int(stu.departure.delay))
            if delays:
                delay_s = int(np.median(delays))

        rows.append(
            dict(
                trip_id=trip_id,
                route_id=route_id,
                direction_id_tu=direction_id,
                delay_s=delay_s,
            )
        )

    df = pd.DataFrame(rows)
    if len(df):
        df["route_id"] = df["route_id"].astype("string")
        df["trip_id"] = df["trip_id"].astype("string")
        df["delay_s"] = pd.to_numeric(df["delay_s"], errors="coerce")  # numeric always
    return df



@st.cache_data(ttl=24*3600, show_spinner=False)
def load_trip_direction_map(gtfs_folder: str) -> dict:
    trips = pd.read_csv(Path(gtfs_folder) / "trips.txt", usecols=["trip_id", "direction_id"])
    trips["trip_id"] = trips["trip_id"].astype("string")
    return dict(zip(trips["trip_id"], trips["direction_id"]))

trip_dir_map = load_trip_direction_map(GTFS_FOLDER)




@st.cache_data(ttl=8, show_spinner=False)
def get_live_positions() -> pd.DataFrame:
    return fetch_ttc_vehicle_positions()


@st.cache_data(ttl=8, show_spinner=False)
def get_live_delays() -> pd.DataFrame:
    return fetch_ttc_trip_updates_delay()


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def load_toronto_geojson():
    r = requests.get(TORONTO_GEOJSON_URL, timeout=30)
    r.raise_for_status()
    return r.json()

def add_delay_class_and_color(df: pd.DataFrame,
                              ontime_window_s: int = 60) -> pd.DataFrame:
    """
    Adds:
      - delay_class: 'early' | 'on_time' | 'late' | 'unknown'
      - color: [r,g,b] for PyDeck
    ontime_window_s: +/- seconds treated as on-time
    """
    out = df.copy()
    out["delay_s"] = pd.to_numeric(out["delay_s"], errors="coerce")

    def cls(d):
        if pd.isna(d):
            return "unknown"
        if d < -ontime_window_s:
            return "early"
        if d > ontime_window_s:
            return "late"
        return "on_time"

    out["delay_class"] = out["delay_s"].apply(cls)

    # RGB colors (early=blue, on-time=green, late=red, unknown=gray)
    color_map = {
        "early":   [30, 90, 220],
        "on_time": [30, 170, 80],
        "late":    [220, 50, 50],
        "unknown": [150, 150, 150],
    }
    out["color"] = out["delay_class"].map(color_map)
    return out

# -----------------------------
# Headway estimate (dominant corridor ordering)
# -----------------------------
def _corridor_order_score(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """
    Compute a 1D ordering score along the dominant axis (PCA) of points.
    Used to approximate 'along-route' ordering without static GTFS shapes.
    """
    X = np.column_stack([lon, lat]).astype(float)
    X = X - X.mean(axis=0, keepdims=True)

    try:
        _, _, vt = np.linalg.svd(X, full_matrices=False)
        axis = vt[0]  # (2,)
    except Exception:
        axis = np.array([0.0, 1.0])  # fallback: latitude

    return X @ axis


def add_headway_estimates(df: pd.DataFrame) -> pd.DataFrame:
    """
    Adds:
      - corridor_pos (float)
      - headway_min (float) per (route_id, direction_id) group (median spacing in time)
    """
    if df is None or df.empty:
        return df

    out = df.copy()
    out["corridor_pos"] = np.nan
    out["headway_min"] = np.nan

    for (route_id, direction_id), g in out.groupby(["route_id", "direction_id"], dropna=False):
        idx = g.index

        score = _corridor_order_score(g["lat"].to_numpy(), g["lon"].to_numpy())
        out.loc[idx, "corridor_pos"] = score

        # need timestamps
        if g["ts"].notna().sum() < 2:
            continue

        gg = g.copy()
        gg["corridor_pos"] = score
        gg = gg.sort_values("corridor_pos")

        ts = pd.to_numeric(gg["ts"], errors="coerce").dropna().to_numpy(dtype=float)
        if len(ts) < 2:
            continue

        diffs = np.diff(ts)
        # remove nonsense: <=0 or huge gaps
        diffs = diffs[(diffs > 0) & (diffs < 3600)]
        if len(diffs) == 0:
            continue

        out.loc[idx, "headway_min"] = float(np.median(diffs) / 60.0)

    return out

def compute_online_metrics(df: pd.DataFrame) -> dict:
    """
    Returns online (live) metrics for the currently filtered dataframe:
      - vehicles
      - median_delay_s (only where delay_s present)
      - pct_late / pct_early / pct_ontime (among rows with delay)
      - headway_min (median of headway_min, typically same within a group)
    """
    out = {}
    out["vehicles"] = int(len(df))

    d = pd.to_numeric(df["delay_s"], errors="coerce")
    d_valid = d.dropna()

    if len(d_valid):
        out["median_delay_s"] = float(np.median(d_valid))
        out["pct_late"] = float((d_valid > 60).mean() * 100)
        out["pct_early"] = float((d_valid < -60).mean() * 100)
        out["pct_ontime"] = float((np.abs(d_valid) <= 60).mean() * 100)
    else:
        out["median_delay_s"] = None
        out["pct_late"] = None
        out["pct_early"] = None
        out["pct_ontime"] = None

    h = pd.to_numeric(df["headway_min"], errors="coerce").dropna()
    out["headway_min"] = float(np.median(h)) if len(h) else None

    return out

# -----------------------------
# Streamlit app
# -----------------------------
st.set_page_config(layout="wide")
st.title("Live TTC Vehicles (GTFS-Realtime) — Route Filter, Delay, Headway")

# refresh every 10 seconds
st_autorefresh(interval=10_000, key="ttc_refresh")

with st.sidebar:
    st.subheader("Map")
    style_name = st.selectbox("Basemap", list(MAP_STYLES.keys()), index=1)
    map_style = MAP_STYLES[style_name]
    show_boundary = st.checkbox("Overlay Toronto neighbourhood boundaries", value=False)

    st.subheader("Filters")
    show_only_with_trip = st.checkbox("Only vehicles with trip_id", value=True)

    st.subheader("Table")
    show_table = st.checkbox("Show table", value=True)

# Fetch live data
df_pos = get_live_positions()
df_delay = get_live_delays()

if df_pos.empty:
    st.error("No vehicles returned from TTC feed right now.")
    st.stop()

if show_only_with_trip:
    df_pos = df_pos[df_pos["trip_id"].notna()].copy()

# Merge delays into positions
if not df_delay.empty:
    df = df_pos.merge(df_delay[["trip_id", "delay_s"]], on="trip_id", how="left")
else:
    df = df_pos.copy()
    df["delay_s"] = np.nan

# --- force numeric dtype to avoid pandas round errors ---
df["delay_s"] = pd.to_numeric(df["delay_s"], errors="coerce")

df["direction_id"] = df["direction_id"].fillna(df["trip_id"].map(trip_dir_map))

# Route filter
route_ids = sorted([r for r in df["route_id"].dropna().unique().tolist()])
selected_route = st.selectbox("Route", ["ALL"] + route_ids)

if selected_route != "ALL":
    df = df[df["route_id"] == selected_route].copy()

show_route_line = st.checkbox("Show route geometry (static GTFS shapes)", value=True)

route_paths_df = pd.DataFrame()
if show_route_line and selected_route != "ALL":
    try:
        route_paths_df = build_route_paths(GTFS_FOLDER, selected_route)
    except Exception as e:
        st.warning(f"Could not load GTFS shapes for route {selected_route}: {e}")
        route_paths_df = pd.DataFrame()

# Direction filter (if provided)
dir_values = sorted([d for d in df["direction_id"].dropna().unique().tolist()])
selected_dir = None
if dir_values:
    selected_dir = st.selectbox("Direction", ["ALL"] + [str(int(d)) for d in dir_values])
    if selected_dir != "ALL":
        df = df[df["direction_id"] == int(selected_dir)].copy()

# Headway
df = add_headway_estimates(df)
df["headway_min"] = pd.to_numeric(df["headway_min"], errors="coerce")
df = add_delay_class_and_color(df, ontime_window_s=60)  # +/- 60s = on-time
metrics = compute_online_metrics(df)

# Center map
if len(df):
    center_lat = float(df["lat"].mean())
    center_lon = float(df["lon"].mean())
else:
    center_lat, center_lon = DEFAULT_CENTER

# Summary metrics
# 
col1, col2, col3, col4 = st.columns(4)

col1.metric("Vehicles online", f"{metrics['vehicles']}")

if metrics["median_delay_s"] is None:
    col2.metric("Median delay online", "—")
else:
    col2.metric("Median delay online", f"{metrics['median_delay_s']:.0f}s")

if metrics["headway_min"] is None:
    col3.metric("Headway online", "—")
else:
    col3.metric("Headway online", f"{metrics['headway_min']:.1f} min")

# show quality mix (if available)
if metrics["pct_late"] is None:
    col4.metric("On-time / Late / Early", "—")
else:
    col4.metric(
        "On-time / Late / Early",
        f"{metrics['pct_ontime']:.0f}% / {metrics['pct_late']:.0f}% / {metrics['pct_early']:.0f}%"
    )

# Map layers


route_layer = None
if show_route_line and not route_paths_df.empty:
    route_layer = pdk.Layer(
    "PathLayer",
    route_paths_df,
    get_path="path",
    get_color=[220, 30, 30],
    get_width=2,
    width_scale=1,
    width_min_pixels=1,
    width_max_pixels=3,
    opacity=0.9,
    pickable=False,
)


vehicle_layer = pdk.Layer(
    "ScatterplotLayer",
    df,
    get_position="[lon, lat]",
    get_radius=35,
    get_fill_color="color",     # <-- color by delay
    get_line_color=[0, 0, 0],
    line_width_min_pixels=1,
    pickable=True,
)

# layers = [vehicle_layer]
layers = []
if route_layer is not None:
    layers.append(route_layer)

layers.append(vehicle_layer)
# tooltip = {"text": "{name}\nVehicle {vehicle_id}\nRoute {route_id}\nDelay {delay_s}s\nHeadway {headway_min}min"}
tooltip = {
    "text": (
        "Vehicle {vehicle_id}\n"
        "Route {route_id}\n"
        "Trip {trip_id}\n"
        "Delay {delay_s}s ({delay_class})\n"
        "Headway {headway_min} min"
    )
}



if show_boundary:
    try:
        geojson = load_toronto_geojson()
        boundary_layer = pdk.Layer(
            "GeoJsonLayer",
            geojson,
            stroked=True,
            filled=False,
            get_line_width=60,
            pickable=False,
        )
        layers.append(boundary_layer)
    except Exception as e:
        st.warning(f"Boundary overlay failed to load: {e}")

tooltip = {
    "text": (
        "Vehicle {vehicle_id}\n"
        "Route {route_id}\n"
        "Trip {trip_id}\n"
        "Dir {direction_id}\n"
        "Delay (s) {delay_s}\n"
        "Headway (min) {headway_min}"
    )
}

deck = pdk.Deck(
    layers=layers,
    initial_view_state=pdk.ViewState(
        latitude=center_lat,
        longitude=center_lon,
        zoom=DEFAULT_ZOOM if selected_route == "ALL" else 12,
    ),
    map_style=map_style,
    tooltip=tooltip,
)

st.pydeck_chart(deck, use_container_width=True)

# Optional table
if show_table:
    view_df = df.copy()
    view_df["delay_s"] = pd.to_numeric(view_df["delay_s"], errors="coerce")
    view_df["headway_min"] = pd.to_numeric(view_df["headway_min"], errors="coerce")
    view_df["delay_min"] = (view_df["delay_s"] / 60.0).round(2)

    cols = [
        "vehicle_id",
        "route_id",
        "direction_id",
        "trip_id",
        "delay_s",
        "delay_min",
        "headway_min",
        "lat",
        "lon",
        "ts",
    ]
    cols = [c for c in cols if c in view_df.columns]

    st.dataframe(
        view_df[cols].sort_values(["route_id", "direction_id", "vehicle_id"], na_position="last"),
        height=360,
        use_container_width=True,
    )
