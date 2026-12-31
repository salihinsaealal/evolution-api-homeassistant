"""Constants for the Evolution API integration."""
from typing import Final

# Integration domain
DOMAIN: Final = "evolution_api"

# Configuration keys
CONF_INSTANCE_ID: Final = "instance_id"
CONF_API_KEY: Final = "api_key"
CONF_SERVER_URL: Final = "server_url"
CONF_VERIFY_SSL: Final = "verify_ssl"

# Saved recipients
SUBENTRY_RECIPIENT: Final = "recipient"
CONF_TARGET: Final = "target"
CONF_KIND: Final = "kind"
CONF_NAME: Final = "name"
CONF_REFRESH: Final = "refresh"
KIND_GROUP: Final = "group"
KIND_PERSON: Final = "person"

# Default configuration
DEFAULT_VERIFY_SSL: Final = True
DEFAULT_TIMEOUT: Final = 30
# The server asks WhatsApp for every group, which is slow on large accounts.
GROUPS_TIMEOUT: Final = 120

# Events
EVENT_CONNECTION_UPDATED: Final = f"{DOMAIN}_connection_updated"
EVENT_GROUPS_UPDATED: Final = f"{DOMAIN}_groups_updated"

# API endpoints - Instance Management
API_ENDPOINT_CONNECTION_STATE: Final = "/instance/connectionState"

# API endpoints - Message Controller
API_ENDPOINT_SEND_TEXT: Final = "/message/sendText"
API_ENDPOINT_SEND_MEDIA: Final = "/message/sendMedia"
API_ENDPOINT_SEND_AUDIO: Final = "/message/sendWhatsAppAudio"
API_ENDPOINT_SEND_STICKER: Final = "/message/sendSticker"
API_ENDPOINT_SEND_LOCATION: Final = "/message/sendLocation"
API_ENDPOINT_SEND_CONTACT: Final = "/message/sendContact"
API_ENDPOINT_SEND_REACTION: Final = "/message/sendReaction"
API_ENDPOINT_SEND_POLL: Final = "/message/sendPoll"

# API endpoints - Chat Controller
API_ENDPOINT_CHECK_IS_WHATSAPP: Final = "/chat/whatsappNumbers"
API_ENDPOINT_FIND_CONTACTS: Final = "/chat/findContacts"

# API endpoints - Group Controller
API_ENDPOINT_FETCH_ALL_GROUPS: Final = "/group/fetchAllGroups"

# Service names
SERVICE_SEND_TEXT: Final = "send_text"
SERVICE_SEND_MEDIA: Final = "send_media"
SERVICE_SEND_AUDIO: Final = "send_audio"
SERVICE_SEND_STICKER: Final = "send_sticker"
SERVICE_SEND_LOCATION: Final = "send_location"
SERVICE_SEND_CONTACT: Final = "send_contact"
SERVICE_SEND_REACTION: Final = "send_reaction"
SERVICE_SEND_POLL: Final = "send_poll"
SERVICE_CHECK_NUMBER: Final = "check_number"
SERVICE_REFRESH_GROUPS: Final = "refresh_groups"

# Service attributes
ATTR_TARGET: Final = "target"
ATTR_RECIPIENT: Final = "recipient"
ATTR_INSTANCE_ID: Final = "instance_id"
ATTR_PHONE_NUMBER: Final = "phone_number"
ATTR_MESSAGE: Final = "message"
ATTR_MEDIA_URL: Final = "media_url"
ATTR_MEDIA_TYPE: Final = "media_type"
ATTR_MEDIA_CAPTION: Final = "caption"
ATTR_FILENAME: Final = "filename"
ATTR_AUDIO_URL: Final = "audio_url"
ATTR_STICKER_URL: Final = "sticker_url"
ATTR_LATITUDE: Final = "latitude"
ATTR_LONGITUDE: Final = "longitude"
ATTR_LOCATION_NAME: Final = "name"
ATTR_LOCATION_ADDRESS: Final = "address"
ATTR_CONTACT_NAME: Final = "contact_name"
ATTR_CONTACT_PHONE: Final = "contact_phone"
ATTR_CONTACT_EMAIL: Final = "contact_email"
ATTR_CONTACT_ORG: Final = "contact_organization"
ATTR_MESSAGE_ID: Final = "message_id"
ATTR_REACTION: Final = "reaction"
ATTR_FROM_ME: Final = "from_me"
ATTR_POLL_NAME: Final = "poll_name"
ATTR_POLL_OPTIONS: Final = "poll_options"
ATTR_POLL_MAX_SELECTIONS: Final = "max_selections"
ATTR_DELAY: Final = "delay"
ATTR_LINK_PREVIEW: Final = "link_preview"
ATTR_MENTION_ALL: Final = "mention_all"
