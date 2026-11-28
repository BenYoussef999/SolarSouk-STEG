from django.core.management.base import BaseCommand

from backend.tunisovereign_core.models import CooperativeUnit, ResourceNodePlot, StakeholderUser
from simulator.tunisian_simulator import SOLAR_NODES

Role = StakeholderUser.Role
TRACK = "Track_07_SolarSouk_STEG"


class Command(BaseCommand):
    help = "Creates demo users (one per role), 4 solar cooperatives and nodes matching the simulator."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="ChangeMe!2026-demo",
                            help="password for all demo users (change it outside a local demo!)")

    def handle(self, *args, **opts):
        U, pw = StakeholderUser.objects, opts["password"]
        users = {}
        for name, role, gov in [("admin_demo", Role.NATIONAL_ADMIN, "Tunis"),
                                ("agent_demo", Role.AGENT_SERVICE, "Tunis"),
                                ("auditor_tozeur", Role.REGIONAL_AUDITOR, "Tozeur"),
                                ("farmer_tozeur", Role.COOP_MEMBER, "Tozeur")]:
            user, created = U.get_or_create(username=name, defaults={"role": role, "governorate": gov})
            if created:
                user.set_password(pw)
                user.save()
            users[name] = user

        for spec in SOLAR_NODES:
            coop, _ = CooperativeUnit.objects.get_or_create(
                name=f"{spec['governorate']} Solar Co-op", governorate=spec["governorate"],
                defaults={"daily_quota_limit": 5000.0, "track_domain": TRACK})
            owner = users["farmer_tozeur"] if spec["governorate"] == "Tozeur" else users["admin_demo"]
            ResourceNodePlot.objects.get_or_create(
                node_code=spec["node_code"],
                defaults={"coop": coop, "owner": owner, "crop_or_sector_type": spec["sector"]})
        self.stdout.write(self.style.SUCCESS(
            f"Seeded users {', '.join(users)} (password: {pw}) and {len(SOLAR_NODES)} solar nodes."))
