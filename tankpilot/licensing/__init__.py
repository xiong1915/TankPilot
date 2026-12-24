"""TankPilot licensing, device binding, remote terms, and Ed25519 auto-updater."""

from tankpilot.licensing.client import (
    InsecureTransportError,
    LicensingApiError,
    LicensingClient,
    is_localhost_http_allowed,
    validate_endpoint_url,
)
from tankpilot.licensing.device_identity import (
    DeviceIdentity,
    DeviceIdentityCorruptedError,
)
from tankpilot.licensing.terms_service import (
    DEFAULT_TERMS_TITLE,
    DEFAULT_TERMS_VERSION,
    TermsDocument,
    TermsService,
    TermsVerificationError,
)
from tankpilot.licensing.updater import (
    StagedUpdate,
    UpdateConsentRequiredError,
    UpdateError,
    UpdateIntegrityError,
    UpdateManager,
    UpdateManifest,
    UpdateVerificationError,
)
from tankpilot.licensing.verifier import (
    DEFAULT_CLOCK_TOLERANCE_SECONDS,
    DEFAULT_POLL_INTERVAL_SECONDS,
    MAX_OFFLINE_GRACE_HOURS,
    REMOTE_REVOCATION_CODES,
    LicensePoller,
    SignedLicenseGate,
)

__all__ = [
    "DEFAULT_CLOCK_TOLERANCE_SECONDS",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DEFAULT_TERMS_TITLE",
    "DEFAULT_TERMS_VERSION",
    "DeviceIdentity",
    "DeviceIdentityCorruptedError",
    "InsecureTransportError",
    "LicensePoller",
    "LicensingApiError",
    "LicensingClient",
    "MAX_OFFLINE_GRACE_HOURS",
    "REMOTE_REVOCATION_CODES",
    "SignedLicenseGate",
    "StagedUpdate",
    "TermsDocument",
    "TermsService",
    "TermsVerificationError",
    "UpdateConsentRequiredError",
    "UpdateError",
    "UpdateIntegrityError",
    "UpdateManager",
    "UpdateManifest",
    "UpdateVerificationError",
    "is_localhost_http_allowed",
    "validate_endpoint_url",
]
