from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.csrf import csrf_exempt
import json
from .utils import call_osrm_route, load_fuel_csv, stations_near_route, plan_fuel_stops, geocode_google

GOOGLE_API_KEY = "YOUR_API_KEY_HERE"
FUEL_CSV_PATH = r"D:\Dot Net\spotter\routing_app\routing_app\fuel-prices-for-be-assessment.csv"

# Load fuel CSV with geocoding
FUEL_DF = load_fuel_csv(FUEL_CSV_PATH, geocode_func=geocode_google, api_key=GOOGLE_API_KEY)

@csrf_exempt
def route_with_fuel(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST only")
    try:
        payload = json.loads(request.body.decode())
    except json.JSONDecodeError:
        return HttpResponseBadRequest("Invalid JSON")

    start, finish = payload.get("start"), payload.get("finish")
    if not start or not finish:
        return HttpResponseBadRequest("Provide 'start' and 'finish'")

    def to_latlon(val):
        if isinstance(val, str):
            lat, lon = geocode_google(val, GOOGLE_API_KEY)
            if lat is None or lon is None:
                raise ValueError(f"Cannot geocode address: {val}")
            return lat, lon
        if isinstance(val, dict):
            return float(val["lat"]), float(val["lon"])
        if isinstance(val, (list, tuple)) and len(val) == 2:
            return float(val[0]), float(val[1])
        raise ValueError("Invalid start/finish format")

    try:
        s_lat, s_lon = to_latlon(start)
        f_lat, f_lon = to_latlon(finish)
    except Exception as e:
        return HttpResponseBadRequest(str(e))

    try:
        route_info = call_osrm_route(s_lat, s_lon, f_lat, f_lon)
    except Exception as e:
        return HttpResponseBadRequest("Routing error: " + str(e))

    candidates = stations_near_route(route_info["coords"], FUEL_DF, max_distance_miles=10.0, sample_step=5)

    try:
        plan = plan_fuel_stops(route_info, candidates, tank_miles=500, mpg=10)
    except Exception as e:
        return HttpResponseBadRequest("Planning error: " + str(e))

    response = {
        "route_geojson": {"type":"LineString", "coordinates": [[lon, lat] for (lat, lon) in route_info["coords"]]},
        "route_miles": route_info["distance_miles"],
        "fuel_stops": plan["stops"],
        "total_cost": plan["total_cost"]
    }
    return JsonResponse(response, safe=False)
