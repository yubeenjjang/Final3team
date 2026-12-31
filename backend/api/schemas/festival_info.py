from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints, ValidationError,
    computed_field, field_serializer, model_validator,
)

from api.providers.route_base import as_kst
from api.schemas.festivals import RegionCode

NoticeType = Literal["operation", "traffic_control", "no_stop", "bus_detour", "road_closure"]
NoticeTargetKind = Literal["subway_station", "subway_line", "bus_stop", "bus_route", "road_segment"]
NoticeTargetIdSystem = Literal["facility", "tmap_station", "seoul_subway", "seoul_bus", "tago_bus", "its_link"]
NoticeMissingField = Literal[
    "targets", "target_ids", "source_published_at", "effective_from", "effective_to", "source_url",
]
NonBlankText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_TARGET_ID_KINDS: dict[NoticeTargetIdSystem, set[NoticeTargetKind]] = {
    "facility": {"subway_station", "bus_stop"},
    "tmap_station": {"subway_station", "bus_stop"},
    "seoul_subway": {"subway_line"},
    "seoul_bus": {"bus_route"},
    "tago_bus": {"bus_route"},
    "its_link": {"road_segment"},
}
PrecipitationType = Literal[
    "none", "rain", "rain_snow", "snow", "drizzle", "drizzle_snow", "snow_flurry"
]
CongestLevel = Literal["여유", "보통", "약간 붐빔", "붐빔"]
CongestColor = Literal["green", "yellow", "orange", "red"]


class Coverage(BaseModel):
    scope: Literal["national", "seoul_only"]
    region_code: RegionCode
    supported: bool


class SourceError(BaseModel):
    code: Literal[
        "FESTIVAL_LOCATION_UNKNOWN", "REGION_UNSUPPORTED", "SOURCE_HTTP_ERROR",
        "SOURCE_RESULT_ERROR", "SOURCE_RETRY_DELAYED", "SOURCE_STALE", "SOURCE_NOT_CONFIGURED",
    ]
    message: str
    retryable: bool


InfoStatus = Literal["ok", "stale", "unavailable", "unsupported", "unverified"]
TransitMode = Literal["all", "subway", "bus"]
TrafficIncidentType = Literal["accident", "construction", "event", "control"]
TrafficIncidentSource = Literal["police_incident", "seoul_topis"]


class InfoResponse(BaseModel):
    is_mock: bool = True
    festival_id: str
    status: InfoStatus = "ok"
    coverage: Coverage
    source: str
    observed_at: datetime | None = None
    notices: list[str] = Field(default_factory=list)
    error: SourceError | None = None


class NoticeTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoticeTargetKind
    name: NonBlankText
    id: NonBlankText | None = None
    id_system: NoticeTargetIdSystem | None = None
    line: NonBlankText | None = None
    lat: Annotated[float, Field(strict=True, ge=-90, le=90)] | None = None
    lng: Annotated[float, Field(strict=True, ge=-180, le=180)] | None = None

    @model_validator(mode="after")
    def validate_target_id(self) -> Self:
        if (self.id is None) != (self.id_system is None):
            raise ValueError("대상 ID와 ID 체계는 함께 입력해야 합니다.")
        if self.id_system is not None and self.kind not in _TARGET_ID_KINDS[self.id_system]:
            raise ValueError("대상 종류와 ID 체계가 일치하지 않습니다.")
        return self


NoticeTargets = Annotated[list[NoticeTarget], Field(max_length=50)]


def _notice_date_time(value: object) -> object:
    # 숫자 문자열도 Unix 시각으로 해석될 수 있어서 ISO 날짜 구분자를 확인한다.
    if not isinstance(value, (str, datetime)) or (isinstance(value, str) and "T" not in value.upper()):
        raise ValueError("시간대가 포함된 date-time이 필요합니다.")
    return value


NoticeDateTime = Annotated[AwareDatetime, BeforeValidator(_notice_date_time)]


class NoticeGeometry(BaseModel):
    format: Literal["notice_targets_v1"] = "notice_targets_v1"
    targets: NoticeTargets = Field(default_factory=list)
    source_published_at: NoticeDateTime | None = None

    @classmethod
    def read(cls, value: object) -> Self:
        if isinstance(value, dict) and value.get("format") == "notice_targets_v1":
            try:
                return cls.model_validate(value)
            except ValidationError:
                pass
        return cls()


class NoticeVerification(BaseModel):
    status: Literal["verified", "unverified"]
    missing: list[NoticeMissingField]


class Notice(BaseModel):
    notice_id: str
    type: NoticeType
    title: str
    content: str | None
    effective_from: datetime | None
    effective_to: datetime | None
    source: str | None
    source_url: str | None = None
    published_at: datetime | None
    control_version: str | None = None
    targets: NoticeTargets = Field(default_factory=list)
    source_published_at: AwareDatetime | None = None

    @classmethod
    def from_geometry(cls, geometry: object, **fields: object) -> Self:
        metadata = NoticeGeometry.read(geometry)
        return cls(targets=metadata.targets, source_published_at=metadata.source_published_at, **fields)

    @computed_field
    @property
    def verification(self) -> NoticeVerification:
        missing: list[NoticeMissingField] = []
        if self.type != "operation":
            if not self.targets:
                missing.append("targets")
            elif any(target.id is None for target in self.targets):
                missing.append("target_ids")
        if self.source_published_at is None:
            missing.append("source_published_at")
        if self.effective_from is None:
            missing.append("effective_from")
        if self.effective_to is None:
            missing.append("effective_to")
        if not self.source_url or not self.source_url.strip():
            missing.append("source_url")
        return NoticeVerification(status="unverified" if missing else "verified", missing=missing)

    @field_serializer("effective_from", "effective_to", "published_at", when_used="json")
    def serialize_time(self, value: datetime | None) -> datetime | None:
        return as_kst(value) if value is not None else None


class NoticeResponse(InfoResponse):
    items: list[Notice] = Field(default_factory=list)


class WeatherGrid(BaseModel):
    nx: int
    ny: int


class WeatherForecast(BaseModel):
    status: Literal["unverified"] = "unverified"


class WeatherForecastItem(BaseModel):
    forecast_at: datetime
    temperature_c: float
    precipitation_mm: float | None
    precipitation_type: PrecipitationType


class RealWeatherForecast(BaseModel):
    status: Literal["ok", "stale"]
    issued_at: datetime
    items: list[WeatherForecastItem]


class FailedWeatherForecast(BaseModel):
    status: Literal["unavailable"] = "unavailable"
    error: SourceError


class WeatherData(BaseModel):
    observed_at: datetime
    temperature_c: float
    precipitation_mm: float
    precipitation_type: PrecipitationType
    grid: WeatherGrid
    forecast: WeatherForecast | RealWeatherForecast | FailedWeatherForecast = Field(default_factory=WeatherForecast)


class WeatherResponse(InfoResponse):
    data: WeatherData | None = None


class TransitArrival(BaseModel):
    line: str
    direction: str | None = None
    heading: str | None = None
    eta_s: int | None = None
    message: str | None = None
    remaining_stops: int | None = None
    crowding: Literal["여유", "보통", "혼잡", "unverified"] | None = None
    is_last: bool | None = None
    bus_type: Literal["general", "low_floor", "articulated"] | None = None


class TransitStation(BaseModel):
    type: Literal["subway", "bus"]
    station_id: str
    name: str
    lat: float
    lng: float
    distance_m: float
    status: InfoStatus = "ok"
    arrivals: list[TransitArrival] = Field(default_factory=list)
    observed_at: datetime | None = None


class TransitResponse(InfoResponse):
    stations: list[TransitStation] = Field(default_factory=list)


FacilityCategory = Literal[
    "toilet", "parking", "hospital", "emergency", "subway_station", "bus_stop",
    "bike_zone", "taxi_stand", "accommodation", "attraction", "locker", "pharmacy",
]


class FacilityItem(BaseModel):
    facility_id: str
    category: FacilityCategory
    name: str
    lat: float
    lng: float
    distance_m: float
    address: str | None = None
    source: str
    ref_code: str | None = None
    extra: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class FacilitiesResponse(InfoResponse):
    categories_status: dict[FacilityCategory, InfoStatus] = Field(default_factory=dict)
    items: list[FacilityItem] = Field(default_factory=list)


class TrafficIncident(BaseModel):
    type: TrafficIncidentType
    title: str
    lat: float
    lng: float
    distance_m: float
    start_at: datetime | None
    end_at: datetime | None
    source: TrafficIncidentSource


class TrafficIncidentResponse(InfoResponse):
    items: list[TrafficIncident] = Field(default_factory=list)


class VisitForecastDay(BaseModel):
    date: date
    rate: float = Field(ge=0, le=100)


class VisitForecast(BaseModel):
    status: Literal["ok", "stale", "unavailable", "unsupported"]
    attraction: str | None = None
    days: list[VisitForecastDay] = Field(default_factory=list)


class RegionDemand(BaseModel):
    indicator: str
    value: float = Field(allow_inf_nan=False)
    base_month: str
    area_name: str


class VisitForecastResponse(InfoResponse):
    forecast: VisitForecast
    region_demand: RegionDemand | None = None


class GeoPoint(BaseModel):
    lat: float
    lng: float


def build_crowd_geometry(
    centroid: tuple[float, float] | None,
    rings: list[list[tuple[float, float]]] | None,
) -> tuple[GeoPoint | None, list[list[GeoPoint]] | None]:
    if rings is None:
        return None, None
    center = GeoPoint(lat=centroid[0], lng=centroid[1]) if centroid is not None else None
    boundary = [[GeoPoint(lat=lat, lng=lng) for lat, lng in ring] for ring in rings]
    return center, boundary


class CrowdForecast(BaseModel):
    time: datetime
    congest_level: CongestLevel
    population_min: int
    population_max: int


class CrowdArea(BaseModel):
    area_code: str
    area_name: str
    relation_type: Literal["contains", "adjacent"]
    congest_level: CongestLevel
    congest_color: CongestColor
    congest_message: str
    population_min: int
    population_max: int
    observed_at: datetime
    forecast: list[CrowdForecast]
    center: GeoPoint | None = None
    boundary: list[list[GeoPoint]] | None = None


class CrowdResponse(InfoResponse):
    is_mock: bool = True
    areas: list[CrowdArea] = Field(default_factory=list)


class NearbyCrowdArea(BaseModel):
    area_code: str
    area_name: str
    distance_m: float
    status: Literal["ok", "stale", "unavailable"]
    data: CrowdArea | None = None
    is_estimate: bool | None = None
    last_success_used: bool = False
    latest_fetch_failed: bool = False
    error: SourceError | None = None
    center: GeoPoint | None = None
    boundary: list[list[GeoPoint]] | None = None


class RealCrowdResponse(CrowdResponse):
    is_mock: Literal[False] = False
    nearby_areas: list[NearbyCrowdArea] = Field(default_factory=list)
    is_estimate: bool | None = None
    unsupported_reason: Literal[
        "outside_seoul", "missing_coordinates", "no_approved_mapping", "no_nearby_areas",
    ] | None = None
    source_url: str
