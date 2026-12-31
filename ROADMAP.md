# Roadmap

Plans can change. Suggestions are welcome as [issues](https://github.com/salihinsaealal/evolution-api-homeassistant/issues).

## Released

### 1.3.0

- Saved recipients, each with its own notify entity, and a `recipient` field in every `send_` action
- Several servers, each with its own recipients and groups
- Message IDs as a response from the `send_` actions, and the answer of `check_number`
- Working reactions, and locations without a name or address
- A prompt for a new API key, Reconfigure, and warnings when WhatsApp or the server is not connected
- Diagnostics download
- Automated tests

### 1.2

- One `target` field for phone numbers and groups, and `instance_id` for each call
- Local files and media sources
- Voice speaker media player
- `refresh_groups` action

### 1.1

- Groups sensor and refresh buttons
- Sending to groups

### 1.0

- Setup in the user interface, the first actions and the connection status sensor

## Next: 1.4.0

- Link WhatsApp again by QR code, and restart the instance, from Home Assistant
- Automation blueprints
- Account details of the connected WhatsApp number
- More translations
- A changelog and issue forms

## Later

- Incoming messages, through webhooks

## Versions

Minor versions add features without breaking existing automations. Patch versions only fix bugs. Breaking changes wait for a new major version.
