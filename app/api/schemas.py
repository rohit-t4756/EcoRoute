from pydantic import BaseModel, Field

class RouteRequest(BaseModel):
    """The route request that the frontend sends.

    Attributes:
        start_lon: The longitude of the start, in degrees.
        end_lon: The longitude of the end, in degrees.
        start_lat: The latitude of the start, in degrees.
        end_lat: The latitude of the end, in degrees.
        profile: The id of the vehicle profile, like car_medium_petrol.
    """
    start_lon:      float = Field(ge=-180.0, le=180.0)
    end_lon:       float = Field(ge=-180.0, le=180.0)
    start_lat:      float = Field(ge=-90.0, le=90.0)
    end_lat:        float = Field(ge=-90.0, le=90.0)
    profile:        str   # I feel we should put profiles in an enum and have the profile data type take from there.
