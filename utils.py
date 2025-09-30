import math
import pandas as pd
import requests
import time

# Haversine distance in miles
def haversine(lat1, lon1, lat2, lon2):
    R = 3958.8  # miles
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi/2)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda/2)**2
    return 2 * R * math.asin(math.sqrt(a))

# Robust geocoding using Google Maps
def geocode_google(address, api_key):
    url = "https://maps.googleapis.com/maps/api/geocode/json"
    params = {"address": address, "key": api_key}
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    data = r.json()
    if data["status"] != "OK":
        print(f"Geocode failed for {address}: {data['status']}")
        return None, None
    loc = data["results"][0]["geometry"]["location"]
    return loc["lat"], loc["lng"]

# Load CSV and geocode
def load_fuel_csv(path, geocode_func, api_key=None):
    df = pd.read_csv(path)
    df.columns = [c.strip() for c in df.columns]

    required_cols = {"Truckstop Name","Retail Price","Address","City","State"}
    if not required_cols.issubset(df.columns):
        raise ValueError(f"CSV must have columns: {required_cols}")

    addresses = df["Address"].astype(str) + ", " + df["City"].astype(str) + ", " + df["State"].astype(str)
    latitudes, longitudes = [], []

    for addr in addresses:
        try:
            if api_key:
                lat, lon = geocode_func(addr, api_key)
            else:
                lat, lon = geocode_func(addr)
            latitudes.append(lat)
            longitudes.append(lon)
            time.sleep(0.3)  # avoid rate limits
        except Exception as e:
            print("Geocode failed for", addr, ":", e)
            latitudes.append(None)
            longitudes.append(None)

    df["latitude"] = latitudes
    df["longitude"] = longitudes
    df = df.rename(columns={"Retail Price":"price", "Truckstop Name":"name"})
    return df[['latitude','longitude','price','name']]

# OSRM route
def call_osrm_route(lat1, lon1, lat2, lon2):
    coords = f"{lon1},{lat1};{lon2},{lat2}"
    url = f"http://router.project-osrm.org/route/v1/driving/{coords}"
    params = {"overview": "full", "geometries": "geojson"}
    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    data = r.json()
    if "routes" not in data or not data["routes"]:
        raise ValueError("No route found")
    route = data["routes"][0]
    coords_latlon = [(pt[1], pt[0]) for pt in route["geometry"]["coordinates"]]
    cum_miles = [0.0]
    for i in range(1, len(coords_latlon)):
        cum_miles.append(cum_miles[-1] + haversine(*coords_latlon[i-1], *coords_latlon[i]))
    return {
        "coords": coords_latlon,
        "cum_miles": cum_miles,
        "distance_miles": cum_miles[-1],
        "duration_s": route["duration"]
    }

# Find stations near route
def stations_near_route(route_coords, fuel_df, max_distance_miles=10.0, sample_step=5):
    pts = route_coords[::sample_step] if sample_step>1 else route_coords
    mins = []
    for idx, row in fuel_df.iterrows():
        lat, lon = row["latitude"], row["longitude"]
        if lat is None or lon is None:
            mins.append(float("inf"))
            continue
        dmin = min(haversine(lat, lon, rlat, rlon) for (rlat, rlon) in pts)
        mins.append(dmin)
    fuel_df = fuel_df.copy()
    fuel_df["min_dist_to_route_miles"] = mins
    return fuel_df[fuel_df["min_dist_to_route_miles"] <= max_distance_miles].reset_index(drop=True)

# Plan fuel stops (greedy)
def plan_fuel_stops(route_info, fuel_df_candidates, tank_miles=500, mpg=10):
    tank_gallons = tank_miles / mpg
    coords = route_info["coords"]
    cum = route_info["cum_miles"]
    total_route_miles = cum[-1]
    current_mile = 0.0
    remaining_gallons = tank_gallons
    stops = []

    station_positions = []
    for idx, row in fuel_df_candidates.iterrows():
        lat, lon = row["latitude"], row["longitude"]
        best_i, best_d = 0, float("inf")
        for i, (rlat, rlon) in enumerate(coords):
            d = haversine(lat, lon, rlat, rlon)
            if d < best_d:
                best_d = d
                best_i = i
        station_positions.append({
            "index": idx,
            "mile": cum[best_i],
            "latitude": lat,
            "longitude": lon,
            "price": float(row["price"]),
            "name": row["name"]
        })
    station_positions.sort(key=lambda s: s["mile"])

    while current_mile < total_route_miles:
        remaining_miles = remaining_gallons * mpg
        max_reach = current_mile + remaining_miles
        if max_reach >= total_route_miles:
            break
        reachable = [s for s in station_positions if s["mile"] > current_mile + 0.001 and s["mile"] <= max_reach]
        if not reachable:
            raise ValueError(f"No stations reachable from mile {current_mile:.1f}. Trip impossible.")
        reachable.sort(key=lambda s: (s["price"], -s["mile"]))
        pick = reachable[0]
        dist_travel = pick["mile"] - current_mile
        fuel_used = dist_travel / mpg
        remaining_gallons -= fuel_used
        gallons_to_fill = max(0.0, tank_gallons - remaining_gallons)
        cost = gallons_to_fill * pick["price"]
        stops.append({
            "mile": pick["mile"],
            "lat": pick["latitude"],
            "lon": pick["longitude"],
            "price": pick["price"],
            "gallons": gallons_to_fill,
            "cost": cost,
            "name": pick["name"]
        })
        remaining_gallons = tank_gallons
        current_mile = pick["mile"]

    total_cost = sum(s["cost"] for s in stops)
    return {"stops": stops, "total_cost": total_cost}
