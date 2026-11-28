"""Process-wide cached skill instances. Building a skill trains an Isolation Forest / Random Forest
(seconds), so it must happen once per process, not once per request or per agent run."""
from functools import lru_cache


@lru_cache(maxsize=1)
def get_anomaly_skill():
    from agent.skills.solar_anomaly import SolarGridAnomalySkill
    return SolarGridAnomalySkill()


@lru_cache(maxsize=1)
def get_forecast_skill():
    from agent.skills.solar_forecast import IrradianceAndLoadForecasterSkill
    return IrradianceAndLoadForecasterSkill()
