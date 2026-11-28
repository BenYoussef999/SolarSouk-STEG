import logging
import os

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Runs the gRPC telemetry ingestion server (StreamTelemetry, TriggerUrgentAudit)."

    def add_arguments(self, parser):
        parser.add_argument("--port", type=int, default=int(os.getenv("GRPC_PORT", "50051")))
        parser.add_argument("--workers", type=int, default=8)

    def handle(self, *args, **opts):
        logging.basicConfig(level=logging.INFO)
        from grpc_service.server import serve
        self.stdout.write(self.style.SUCCESS(f"gRPC server on :{opts['port']} (Ctrl+C to stop)"))
        try:
            serve(opts["port"], opts["workers"], block=True)
        except KeyboardInterrupt:
            self.stdout.write("stopped")
