from django.db import models
from django.contrib.auth.models import AbstractUser
import uuid


class StakeholderUser(AbstractUser):
    class Role(models.TextChoices):
        COOP_MEMBER = "COOP_MEMBER", "Farmer / Citizen / Field Operator"
        REGIONAL_AUDITOR = "REGIONAL_AUDITOR", "Regional GDA / PCT / Municipal Auditor"
        NATIONAL_ADMIN = "NATIONAL_ADMIN", "Governorate / National Ministry Admin"
        AGENT_SERVICE = "AGENT_SERVICE", "Autonomous AI Agent & MCP Service Account"

    role = models.CharField(max_length=24, choices=Role.choices, default=Role.COOP_MEMBER)
    governorate = models.CharField(max_length=64, db_index=True, default="Tozeur")
    wallet_address = models.CharField(max_length=42, blank=True, null=True)
    preferred_dialect = models.CharField(max_length=16, default="ar-TN")


class CooperativeUnit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    governorate = models.CharField(max_length=64, db_index=True)
    track_domain = models.CharField(max_length=64, default="Track_07_SolarSouk_STEG")
    daily_quota_limit = models.FloatField(help_text="Max daily green-energy settlement quota (kWh)")
    contract_address = models.CharField(max_length=42, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class ResourceNodePlot(models.Model):
    coop = models.ForeignKey(CooperativeUnit, on_delete=models.CASCADE, related_name="nodes")
    owner = models.ForeignKey(StakeholderUser, on_delete=models.CASCADE, related_name="owned_nodes")
    node_code = models.CharField(max_length=32, unique=True)
    crop_or_sector_type = models.CharField(max_length=64)
    allocated_share_pct = models.FloatField(default=10.0)
    is_valve_or_dispatch_active = models.BooleanField(default=False)


class TelemetryReading(models.Model):
    class MetricType(models.TextChoices):
        SOIL_MOISTURE = "MOISTURE", "Soil Moisture (%)"
        AQUIFER_FLOW = "FLOW", "Flow / Dispensation Rate (L/min or Units/h)"
        TEMPERATURE = "TEMP", "Ambient / Cold-Chain Temperature (C)"
        PRESSURE_OR_STOCK = "STOCK", "Piezo Pressure / Inventory Level"

    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="readings")
    timestamp = models.DateTimeField(db_index=True)
    metric_type = models.CharField(max_length=16, choices=MetricType.choices)
    value = models.FloatField()
    ingestion_protocol = models.CharField(max_length=16, default="gRPC")

    class Meta:
        indexes = [models.Index(fields=["node", "metric_type", "-timestamp"])]


class AnomalyAndForecastEvent(models.Model):
    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        CRITICAL = "CRITICAL", "Critical Breach / Leak / Diversion"

    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="anomalies")
    detected_at = models.DateTimeField(auto_now_add=True)
    anomaly_type = models.CharField(max_length=64)
    severity = models.CharField(max_length=16, choices=Severity.choices)
    isolation_forest_score = models.FloatField()
    forecasted_deficit_24h = models.FloatField(default=0.0)


class AgentLoopExecution(models.Model):
    # Links an execution to the plot it concerned (needed for the nested GraphQL query).
    node = models.ForeignKey(ResourceNodePlot, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="agent_executions")
    thread_id = models.CharField(max_length=64, db_index=True)
    trigger_source = models.CharField(max_length=64)
    darja_transcript = models.TextField(blank=True)
    parsed_intent_json = models.JSONField(default=dict)
    graph_path = models.JSONField(default=list, help_text="Ordered LangGraph nodes executed, incl. every replan pass")
    mcp_tools_invoked = models.JSONField(default=list)
    skills_executed = models.JSONField(default=list)
    final_recommendation = models.TextField()
    confidence_score = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)


class OnChainZKReceipt(models.Model):
    agent_execution = models.OneToOneField(AgentLoopExecution, on_delete=models.CASCADE, related_name="zk_receipt")
    zk_commitment_hash = models.CharField(max_length=66, unique=True)
    public_inputs_json = models.JSONField(default=dict)
    tx_hash = models.CharField(max_length=66, unique=True)
    block_number = models.PositiveIntegerField()
    network_name = models.CharField(max_length=32, default="Foundry-Anvil-Local")
    is_verified_on_chain = models.BooleanField(default=True)


class SolarTelemetryReading(models.Model):
    """Track 07 inverter, battery and irrigation-pump telemetry at a timestamp."""
    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="solar_readings")
    timestamp = models.DateTimeField(db_index=True)
    generation_kwh = models.FloatField()
    battery_soc_pct = models.FloatField()
    pump_load_kw = models.FloatField()
    irradiance_wm2 = models.FloatField()
    voltage_v = models.FloatField(default=220.0)
    feeder_load_pct = models.FloatField(default=0.0)
    # Optional ground-truth label, used only for supervised evaluation/benchmarking.
    is_known_anomaly = models.BooleanField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["node", "-timestamp"])]
        constraints = [models.UniqueConstraint(fields=["node", "timestamp"],
                                               name="uniq_solar_reading_per_node_timestamp")]
        ordering = ["timestamp"]

    def __str__(self):
        return f"{self.node.node_code} @ {self.timestamp.isoformat()}"


class SolarMLAnalysisEvent(models.Model):
    """Persist the last Track 07 anomaly/forecast analysis for a resource node."""
    node = models.ForeignKey(ResourceNodePlot, on_delete=models.CASCADE, related_name="solar_ml_events")
    analyzed_at = models.DateTimeField(auto_now_add=True)
    is_anomaly = models.BooleanField(default=False)
    severity = models.CharField(max_length=16, default="NONE")
    anomaly_type = models.CharField(max_length=160, blank=True)
    isolation_forest_score = models.FloatField(default=0.0)
    rolling_z_score = models.FloatField(default=0.0)
    voltage_out_of_range = models.BooleanField(default=False)
    evening_feeder_overload = models.BooleanField(default=False)
    forecast_json = models.JSONField(default=list, blank=True)
    evaluation_json = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-analyzed_at"]


class ExternalWeatherContext(models.Model):
    """Open-Meteo weather / evapotranspiration snapshot pushed by the n8n scheduled workflow."""
    governorate = models.CharField(max_length=64, db_index=True)
    et0_mm = models.FloatField(help_text="FAO-56 reference evapotranspiration (mm/day)")
    temp_max_c = models.FloatField()
    source = models.CharField(max_length=32, default="open-meteo")
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]
