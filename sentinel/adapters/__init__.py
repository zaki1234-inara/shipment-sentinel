from .acme import AcmeFreight
from .base import Adapter
from .blueline import BlueLine
from .coastal import CoastalExpress

# Onboarding a new carrier = write one adapter class and add it here.
ADAPTERS = [AcmeFreight(), BlueLine(), CoastalExpress()]

__all__ = ["ADAPTERS", "Adapter", "AcmeFreight", "BlueLine", "CoastalExpress"]
