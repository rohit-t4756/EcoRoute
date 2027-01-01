

def to_feature(route: dict) -> dict:
    """Converts one route of the engine to a GeoJSON Feature.

    The engine gives the points as [lat, lon] but GeoJSON needs [lon, lat], so we swap them.

    Args:
        route: One route from the engine's answer.

    Returns:
        A Feature with the line in "geometry" and everything else in "properties".
    """
    return {
        "type": "Feature",
        "geometry": {
            "type": "LineString",
            "coordinates" : [[b, a] for a, b in route['geometry']]
        },
        "properties": {k: v for k, v in route.items() if k != "geometry"}
    }

def to_feature_collection(result: dict) -> dict:
    """Converts all the routes of the engine to a GeoJSON FeatureCollection.

    Args:
        result: The "result" part of the engine's answer.

    Returns:
        A FeatureCollection with one Feature per route, in the same order as the engine.
        The vehicle profile and the warnings are added next to the routes.
    """
    return {
        "type": "FeatureCollection",
        "features": [to_feature(route=r) for r in result['routes']],
        "profile": result['profile'],
        "warnings": result['warnings']
    }
    