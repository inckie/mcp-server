from __future__ import annotations

import json

def parse_trains_json(json_text: str) -> list[dict[str, object]]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError:
        return []
        
    trains: list[dict[str, object]] = []
    loop_names = {
        "OMN": "Omni",
        "BKL": "Brickell",
        "INN": "Inner"
    }

    for item in data:
        if item.get("OutOfService") == "1":
            continue
            
        id_str = item.get("ID")
        try:
            id_val = int(id_str) if id_str else 0
        except ValueError:
            id_val = 0
            
        lat = item.get("Latitude")
        lon = item.get("Longitude")
        if not id_val or lat is None or lon is None:
            continue
            
        shape_id = item.get("ShapeID")
        
        train_data = {
            "id": id_val,
            "latitude": lat,
            "longitude": lon,
        }
        if shape_id:
            train_data["loopId"] = shape_id
            train_data["loopName"] = loop_names.get(shape_id, shape_id)
            
        trains.append(train_data)
        
    return trains


def parse_arrivals_json(json_text: str) -> list[dict[str, object]]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError:
        return []
        
    arrivals: list[dict[str, object]] = []
    
    for item in data:
        loop_id = item.get("LoopID")
        loop_name = item.get("LoopName")
        if not loop_id or not loop_name or loop_name == "***":
            continue
            
        times: list[str] = []
        
        # Estimate 1
        est1 = item.get("Estimate1")
        time1_est = item.get("Time1Est")
        arr_time1 = item.get("ArrivalTime1")
        
        if est1 is not None and str(est1).strip():
            est1_str = str(est1).strip()
            times.append(est1_str if "min" in est1_str.lower() else f"{est1_str} min")
        elif time1_est is not None and str(time1_est).strip():
            val1 = str(time1_est).strip()
            if "min" in val1.lower():
                times.append(val1)
            else:
                try:
                    secs = float(val1)
                    times.append(f"{round(secs / 60)} min")
                except ValueError:
                    times.append(val1)
        elif arr_time1 and str(arr_time1).strip():
            times.append(str(arr_time1).strip())
            
        # Estimate 2
        est2 = item.get("Estimate2")
        time2_est = item.get("Time2Est")
        arr_time2 = item.get("ArrivalTime2")
        
        if est2 is not None and str(est2).strip():
            est2_str = str(est2).strip()
            times.append(est2_str if "min" in est2_str.lower() else f"{est2_str} min")
        elif time2_est is not None and str(time2_est).strip():
            val2 = str(time2_est).strip()
            if "min" in val2.lower():
                times.append(val2)
            else:
                try:
                    secs = float(val2)
                    times.append(f"{round(secs / 60)} min")
                except ValueError:
                    times.append(val2)
        elif arr_time2 and str(arr_time2).strip():
            times.append(str(arr_time2).strip())
            
        if times:
            arrivals.append({
                "loopId": loop_id,
                "loopName": loop_name,
                "arrivals": times
            })
            
    return arrivals


def parse_stations_json(json_text: str) -> list[dict[str, object]]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError:
        return []
        
    stations: list[dict[str, object]] = []
    
    for item in data:
        station_id = item.get("StationID")
        title = item.get("Station")
        lat = item.get("Lat")
        lon = item.get("Long")
        
        if not station_id or not title or lat is None or lon is None:
            continue
            
        station_data = {
            "id": station_id,
            "title": title,
            "latitude": lat,
            "longitude": lon,
        }
        
        for key, json_key in [
            ("address", "Address"),
            ("city", "City"),
            ("state", "State"),
            ("zip", "Zip"),
            ("stationIdShow", "StationIDshow"),
            ("connectingOther", "ConnectingOther"),
            ("placesOfInterest", "PlacesOfInterest"),
            ("other", "Other"),
        ]:
            val = item.get(json_key)
            if val is not None:
                station_data[key] = val
                
        stations.append(station_data)
        
    return stations


def parse_shape_loops_json(json_text: str) -> list[str]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError:
        return []
        
    loops: list[str] = []
    
    for item in data:
        route_id = item.get("Id") or item.get("RouteID")
        if route_id and route_id not in loops:
            loops.append(route_id)
            
    return loops


def parse_loop_shape_json(json_text: str, loop_id: str) -> list[dict[str, object]]:
    try:
        data = json.loads(json_text)
    except json.JSONDecodeError:
        return []
        
    points: list[dict[str, object]] = []
    target_id = (loop_id or "").strip().upper()
    
    for item in data:
        route_id = (item.get("Id") or item.get("RouteID") or "").strip().upper()
        if route_id == target_id:
            points_list = item.get("Shapes") or item.get("Points") or []
            for index, pt in enumerate(points_list):
                lat = pt.get("Latitude")
                lon = pt.get("Longitude")
                if lat is not None and lon is not None:
                    points.append({
                        "loopId": loop_id,
                        "order": index + 1,
                        "latitude": lat,
                        "longitude": lon,
                    })
            break
            
    return points


