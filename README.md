# Evolution API for Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![Release](https://img.shields.io/github/v/release/salihinsaealal/evolution-api-homeassistant)](https://github.com/salihinsaealal/evolution-api-homeassistant/releases)

This integration sends WhatsApp messages from Home Assistant through your own [Evolution API](https://evolution-api.com/) server. Save the people and groups you write to, then use them in automations like any other notification target. It can also send photos, videos, documents, voice notes, stickers, locations, contact cards, polls and reactions.

It only sends. Incoming messages are not supported.

## Requirements

- Home Assistant 2025.3 or newer.
- An Evolution API v2 server that Home Assistant can reach, with an instance that is connected to WhatsApp.
- The name of that instance, and an API key: either the server's global key or the instance's own.

Evolution API 2.3.8 is recommended. Earlier 2.3 versions can lose the WhatsApp connection about every 50 minutes. Version 2.4.0 has the same fix, but see [Limitations](#limitations) before you update to it.

## Installation

### HACS

1. Open HACS, then choose **Custom repositories** from the three-dot menu.
2. Add `https://github.com/salihinsaealal/evolution-api-homeassistant` with the type **Integration**.
3. Search for "Evolution API", open it and download it.
4. Restart Home Assistant.

### Manual

Copy the folder `custom_components/evolution_api` from this repository into the `custom_components` folder of your Home Assistant configuration, then restart Home Assistant.

## Setup

Go to **Settings > Devices & services > Add integration** and choose **Evolution API**.

| Field | What to enter |
|---|---|
| Server URL | The address of the server, starting with `http://` or `https://` |
| Instance ID | The name of the instance, as shown in the Evolution API manager |
| API Key | The server's global key or the key of the instance |
| Verify SSL Certificate | Turn this off only if the server uses a self-signed certificate |

Home Assistant checks the connection before it saves, so WhatsApp must be connected at that moment. For a second instance or server, add the integration again.

## Recipients

A recipient is a person or group saved under a name.

1. Go to **Settings > Devices & services > Evolution API** and choose **Add recipient**.
2. Choose **Group** or **Person**.
3. Pick one from the list, or type a phone number or group ID. The first list of groups can take up to two minutes.
4. Leave the name blank to use the one from the list. A name is required for a value you typed.

Each recipient becomes a notify entity, such as `notify.whatsapp_family_group`. You can change its name or number later and the entity stays the same. If you change the entity ID itself, update the automations that use it.

A recipient always sends through the server and instance it was added to.

### Numbers and group IDs

You can also send without saving a recipient by putting a number or group ID in `target`.

| Type | Format |
|---|---|
| Phone number | Country code and number, digits only: `15551234567` |
| Group ID | `120363000000000000@g.us` |

Evolution API ignores `+`, spaces, brackets and hyphens in a phone number. It adds a missing `@g.us` only when the ID has 18 digits or more, so it is safer to write it out.

To find a group ID, press the **Refresh Groups** button. Then open the Groups sensor under **Developer tools > States** and look in its `groups` attribute. It lists only the first 50 groups; **Add recipient** lists them all.

## Sending

### Text to a recipient

Use the notify entity. This is all most automations need.

```yaml
action: notify.send_message
target:
  entity_id: notify.whatsapp_family_group
data:
  title: Front door
  message: The door has been open for ten minutes.
```

The title is optional and appears in bold above the message.

### Actions

Use the integration's own actions for everything else. They are also in the automation editor, so you do not have to write YAML.

| Action | Required | Optional |
|---|---|---|
| `evolution_api.send_text` | `message` | `link_preview`, `mention_all`, `delay` |
| `evolution_api.send_media` | `media_url`, `media_type` | `caption`, `filename`, `delay` |
| `evolution_api.send_audio` | `audio_url` | `delay` |
| `evolution_api.send_sticker` | `sticker_url` | `delay` |
| `evolution_api.send_location` | `latitude`, `longitude` | `name`, `address`, `delay` |
| `evolution_api.send_contact` | `contact_name`, `contact_phone` | `contact_email`, `contact_organization` |
| `evolution_api.send_poll` | `poll_name`, `poll_options` | `max_selections`, `delay` |
| `evolution_api.send_reaction` | `message_id`, `reaction` | `from_me` |
| `evolution_api.check_number` | `phone_number` | |
| `evolution_api.refresh_groups` | | |

Every `send_` action also needs exactly one of these:

- `recipient`: the notify entity of a saved recipient.
- `target`: a phone number or group ID. The message goes through the first server you added that is loaded. Add `instance_id` to use another instance on that same server; the API key must be valid for it. To reach a different server, use a recipient.

`instance_id` cannot be combined with `recipient`.

Details of some fields:

- `link_preview` is on unless you set it to `false`.
- `mention_all` notifies everyone in a group. It is off by default and does nothing in a private chat.
- `delay` is in milliseconds. The other person sees you typing or recording during that time. The action finishes only after the delay, so the next step of an automation waits for it too.
- `media_type` is `image`, `video` or `document`.
- `filename` is the name the other person sees. Always set it for a document, with the extension, because the file type is taken from it.
- `contact_phone` must be at least 10 characters, so include the country code.
- `poll_options` is one line of 2 to 10 different options, separated by commas. `max_selections` is 1 by default and can be up to 10.
- `from_me` is on by default. Turn it off to react to a message the other person sent in a private chat.

### Files

`media_url`, `audio_url` and `sticker_url` accept:

- **A web address.** The Evolution API server downloads it, so the link must work from there and open without signing in.
- **A path on the Home Assistant machine**, such as `/config/www/snapshot.jpg`. Home Assistant reads the file and sends it along. The file must be in `/config/www`, a media folder, or a folder you [allow](#files-from-other-folders).
- **A media source**, for local media, or text-to-speech for audio:
  - `media-source://media_source/local/chime.mp3` is the file `chime.mp3` in the **My media** folder.
  - `media-source://tts/tts.piper?message=Dinner` speaks "Dinner" with the entity `tts.piper`.

Base64 data is not accepted.

#### Files from other folders

Every Home Assistant user can use these actions, so files such as `/config/secrets.yaml` are refused. To send files from another folder, add that folder to `configuration.yaml` and restart Home Assistant:

```yaml
homeassistant:
  allowlist_external_dirs:
    - /config/reports
```

Files in its subfolders can then be sent too, so do not add `/config` itself.

### Examples

Send a camera snapshot when someone rings the doorbell:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.doorbell
    to: "on"
actions:
  - action: camera.snapshot
    target:
      entity_id: camera.front_door
    data:
      filename: /config/www/doorbell.jpg
  - action: evolution_api.send_media
    data:
      recipient: notify.whatsapp_family_group
      media_url: /config/www/doorbell.jpg
      media_type: image
      caption: Someone is at the door
```

Files in `/config/www` can be opened by anyone who can reach your Home Assistant and knows the file name.

Send a document to a number that is not saved:

```yaml
action: evolution_api.send_media
data:
  target: "15551234567"
  media_url: https://example.com/report.pdf
  media_type: document
  filename: Monthly report.pdf
```

Speak a message as a voice note. Replace `tts.piper` with your own text-to-speech entity:

```yaml
action: evolution_api.send_audio
data:
  recipient: notify.whatsapp_family_group
  audio_url: media-source://tts/tts.piper?message=Dinner is ready
```

Send a sticker. WebP works best:

```yaml
action: evolution_api.send_sticker
data:
  recipient: notify.whatsapp_family_group
  sticker_url: https://example.com/sticker.webp
```

Send where someone is:

```yaml
action: evolution_api.send_location
data:
  recipient: notify.whatsapp_family_group
  latitude: "{{ state_attr('person.john', 'latitude') }}"
  longitude: "{{ state_attr('person.john', 'longitude') }}"
  name: John
```

Send a contact card:

```yaml
action: evolution_api.send_contact
data:
  recipient: notify.whatsapp_family_group
  contact_name: Jane Doe
  contact_phone: "+15557654321"
  contact_organization: Example Plumbing
```

Ask a question:

```yaml
action: evolution_api.send_poll
data:
  recipient: notify.whatsapp_family_group
  poll_name: What's for dinner?
  poll_options: Pizza, Sushi, Tacos
```

### Using the response

The `send_` actions can return the ID of the message. This example reports an open door, then adds a check mark to the same message once the door is closed:

```yaml
sequence:
  - action: evolution_api.send_text
    data:
      recipient: notify.whatsapp_family_group
      message: The garage door is open.
    response_variable: sent
  - wait_for_trigger:
      - trigger: state
        entity_id: binary_sensor.garage_door
        to: "off"
  - action: evolution_api.send_reaction
    data:
      recipient: notify.whatsapp_family_group
      message_id: "{{ sent.message_id }}"
      reaction: "✅"
```

The response contains `message_id` and `chat_id`. Either is empty (`null`) if the server did not return it. To remove a reaction, send it again with `reaction: ""`.

Some Brazilian, Mexican and Argentine numbers exist in two forms, with and without an extra digit. The server may then refuse the reaction although the message arrived. In that case, replace the `recipient` line of the reaction with `target: "{{ sent.chat_id }}"`. Like every `target`, this goes through the first server, so it only works if the message was sent through that server too.

`check_number` asks the first server about a phone number and returns the answer. In this example, `check.results[0].exists` tells whether it is on WhatsApp:

```yaml
action: evolution_api.check_number
data:
  phone_number: "15551234567"
response_variable: check
```

`refresh_groups` returns nothing. It updates the Groups sensor of every server. If some servers fail, that is only written to the log; the action reports an error when all of them fail.

### Voice speaker

Each instance also has a media player that sends audio as a voice note. It is meant for tools that can only call `media_player.play_media`; otherwise `send_audio` is simpler. The number or group ID goes under `extra`, which is only available in YAML:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.evolution_api_main_voice_speaker
data:
  media_content_id: https://example.com/message.mp3
  media_content_type: music
  extra:
    target: "15551234567"
```

`extra` can also contain `instance_id`. The speaker accepts the same kinds of [files](#files) as the actions, but only audio. If sending fails, the reason is only written to the Home Assistant log.

## Entities

Each instance has these entities. `main` stands for your instance ID in lowercase, with underscores for spaces and symbols: `My Phone` becomes `my_phone`.

| Entity | Purpose |
|---|---|
| `sensor.evolution_api_main_connection_status` | `open`, `connecting` or `close`. Checked every minute. `unavailable` if the check fails, `unknown` if the answer has no state. |
| `sensor.evolution_api_main_groups` | Number of groups. The `groups` attribute lists the ID, name and size of the first 50. |
| `button.evolution_api_main_refresh_groups` | Gets the list of groups again. The list is not refreshed automatically. |
| `button.evolution_api_main_refresh_connection` | Checks the connection now. |
| `media_player.evolution_api_main_voice_speaker` | Sends audio. See [Voice speaker](#voice-speaker). |

Each recipient adds one notify entity, such as `notify.whatsapp_family_group`.

## Troubleshooting

### Setup fails

- **Failed to connect:** check that the server URL starts with `http://` or `https://`, and that Home Assistant can reach it.
- **Invalid API key:** check that the key belongs to this server or instance.
- **Instance not found:** check the instance name and the server URL.
- **Instance is not connected:** open the Evolution API manager and scan the QR code with your phone.
- **Needs to be activated:** the server runs Evolution API 2.4.0 or newer. See [Limitations](#limitations).

### Home Assistant shows a warning

A warning appears under **Settings > System > Repairs** when three checks in a row fail, which takes about three minutes. It goes away by itself once the problem is solved. These warnings, and the prompt for a new API key, rely on the Connection Status sensor: if you disable it, the connection is no longer checked regularly.

- **WhatsApp is disconnected:** scan the QR code again in the Evolution API manager.
- **The server is not responding:** check that the server is running and activated, and that the server URL and instance ID are correct.

### Home Assistant asks for a new API key

The server rejected the key. Enter the new one under **Settings > Devices & services**. Everything else is kept, including your recipients.

The prompt can also appear although the key is right, for example after the server's database was down. Entering the same key again clears it.

### The server has a new address

Open **Settings > Devices & services > Evolution API** and choose **Reconfigure** from the three-dot menu of the server. The **Configure** button changes the same details. Your recipients are kept. The new details are saved only if the server answers and WhatsApp is connected.

### A message does not arrive

- Look at the error in the automation's trace or under **Settings > System > Logs**.
- Check that the number includes the country code. `check_number` tells whether it is on WhatsApp.
- If a file fails, check that the Evolution API server can open the link.

### Groups are missing

Press **Refresh Groups**, or tick **Refresh list** when you add a recipient. WhatsApp must be connected. This can take up to two minutes.

### Reporting a problem

[Open an issue](https://github.com/salihinsaealal/evolution-api-homeassistant/issues) and attach the diagnostics file. You find **Download diagnostics** in the three-dot menu of the server, on the Evolution API page.

From this integration, the file contains only its version, the SSL setting, the connection state, whether the last check worked, and how many groups and recipients there are. It has no API key, address, instance name, phone numbers or names. Home Assistant adds general information about your system, such as its version and your other custom integrations.

Debug logs do contain phone numbers. Remove those before you share a log.

## Limitations

- Evolution API usually connects as a linked device, through an unofficial WhatsApp library. WhatsApp may change something that breaks it, or block a number that sends too much. Do not depend on it for safety alarms alone.
- In a group you can only react to your own messages.
- Evolution API 2.4.0 must be activated on its manager page before it answers. Until then, nothing can be sent.
- Evolution API 2.4.0 refuses to download files from private network addresses, such as `http://192.168.1.10/photo.jpg`. Use a path on the Home Assistant machine instead, or set `OUTBOUND_ALLOW_PRIVATE_NETWORK=true` on the server.

## Upgrading

### To 1.3.1

Files on the Home Assistant machine are sent only from `/config/www`, the media folders, and folders listed in `allowlist_external_dirs`. Before, any file could be sent. If an automation sends files from elsewhere, [allow that folder](#files-from-other-folders).

### To 1.3.0

Your settings, entities and automations keep working. These things changed:

- Home Assistant 2025.3 is the minimum. On an older version, keep the release you have.
- With several servers, `refresh_groups` gets the groups of each server. Before, every server was given the groups of the first one.
- `refresh_groups` treats an unreadable list as a failure and keeps the previous one. Before, it stored an empty list. The action reports an error only when every server fails.
- Media sources work for local media, and when Home Assistant itself uses HTTPS.
- Reactions work, and so do locations without a name or address. The server used to reject both.

### From 1.1.x

Version 1.2 replaced two fields in all `send_` actions. Automations written for 1.1.x have to be changed.

| Old field | New field |
|---|---|
| `phone_number` | `target`, with the phone number |
| `group_id` | `target`, with the group ID |

`check_number` still uses `phone_number`.

#### Before (v1.1.x)

```yaml
action: evolution_api.send_text
data:
  group_id: "120363000000000000@g.us"
  message: Hello
```

#### After

```yaml
action: evolution_api.send_text
data:
  target: "120363000000000000@g.us"
  message: Hello
```

## Removal

1. Go to **Settings > Devices & services > Evolution API** and choose **Delete** from the three-dot menu of each server. This also removes its recipients.
2. Open Evolution API in HACS and choose **Remove** from the three-dot menu. If you installed it manually, delete `custom_components/evolution_api`.
3. Restart Home Assistant.

The last list of groups stays behind in `.storage/evolution_api_data_<ID>` in your configuration folder. You can delete that file.

## License and disclaimer

Released under the [MIT License](LICENSE). Pull requests are welcome.

This project is not affiliated with WhatsApp or Meta. Follow WhatsApp's Terms of Service when you use it.
