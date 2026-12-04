"""Constants for the Kenwood World integration.

Values in this file were extracted from the Kenwood World Android app
(com.kenwood.world, version k2.62.1.17380). See docs/API.md.
"""

from __future__ import annotations

DOMAIN = "kenwood_world"

# Backend ("Drop Kitchen" platform by Adaptics, used by Kenwood World).
DEFAULT_BASE_URL = "https://api.getdrop.io/"
ORGANIZATION_ID = 2
TOKEN_PATH = f"api/v1/organizations/{ORGANIZATION_ID}/auth/token"
REVOKE_PATH = f"api/v1/organizations/{ORGANIZATION_ID}/auth/revoke"
USER_ME_PATH = "api/v1/users/me/"

# OAuth2 client credentials embedded in the public Android app.
OAUTH_CLIENT_ID = "ad87ad75-c167-41b4-8e10-fda2a94c83d6"
OAUTH_CLIENT_SECRET = "yKWg6EgJ8HXyQLNf0zn4f3jLx2toM3xO"

# Event channel types accepted by GET {user_uri}/events?type=...
# (server: "Invalid type, it should be either ws, mqtt or mqtt5").
# The app picks the channel from each appliance's "socket_type".
EVENTS_TYPE_WS = "ws"
EVENTS_CHANNEL_TYPES = ("mqtt", "mqtt5")

# Config entry keys
CONF_BASE_URL = "base_url"
CONF_USER_ID = "user_id"
CONF_USER_URI = "user_uri"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_MQTT_CLIENT_ID = "mqtt_client_id"

# Appliance ids (Drop catalogue) of Kenwood models with Wi-Fi connectivity.
CONNECTED_APPLIANCES = {
    "168": "kCook Multi Smart",
    "195": "CookEasy+",
    "209": "Cooking Chef XL",
}

MANUFACTURER = "Kenwood"

# Dispatcher signal sent when an appliance state changes.
SIGNAL_APPLIANCE_UPDATE = f"{DOMAIN}_appliance_update_{{}}"

# --------------------------------------------------------------------------
# Kenwood Me (com.kenwood.kos) – Adaptics KitchenOS / "Fresco" platform
PLATFORM_WORLD = "world"
PLATFORM_ME = "me"
CONF_PLATFORM = "platform"

KOS_REGION = "us-east-2"
KOS_CLIENT_ID = "44e3ff4fchrleuposu7ka0tjoh"
KOS_COGNITO_URL = f"https://cognito-idp.{KOS_REGION}.amazonaws.com/"
KOS_API_URL = "https://api.fresco-kitchenos.com/"
KOS_WEBSOCKET_URL = "wss://notifications.fresco-kitchenos.com/"
