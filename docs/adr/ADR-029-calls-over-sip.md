# ADR-029: Calls over SIP, then Matrix

## Status

Accepted

Date: 2026-12-27; accepted 2026-12-27

## Context

People want to talk from one room to another, and to call people outside the house. Home Assistant can
speak on a satellite and ask a question there, but has no live two-way call between satellites. Its
VoIP integration connects a phone to Assist, not to another person.

SIP is the open standard for calls. Desk phones, phone apps and phone lines use it. VoIP Stack
([Home Assistant integration](https://github.com/n-IA-hane/esphome-intercom),
[ESPHome component](https://github.com/n-IA-hane/esphome-voip-stack), both MIT) makes ESPHome devices
SIP phones and runs the exchange inside Home Assistant. It is actively released, and less than a year
old. Matrix also carries calls, but needs a homeserver with its own call servers, which few
households have.

## Decision

1. **SIP first.** Calls between satellites, and to people, go over SIP.
2. **Seneschal starts and ends calls and carries none.** It asks the exchange through Home
   Assistant, as its own user. The audio goes between the phones and the exchange. Seneschal never
   records it, and hears only what follows the wake word on a satellite, so that a call can be hung
   up by voice.
3. **VoIP Stack is the first exchange supported,** behind an interface with three parts: call,
   answer or decline, and hang up. Household members see the same thing whichever exchange is
   used. It is optional, and installed by the administrator; Seneschal does not ship it.
4. **Any satellite that is a SIP phone can take part:** an ESPHome one with VoIP Stack's firmware, or
   a Linux one with a SIP program beside the voice assistant.
5. **Matrix second,** as another way to reach a contact, for households that run a homeserver. A
   small companion joins the call for the satellite, so the core gains no media library.
6. **Only saved contacts are called.** A number someone says is never dialled.
7. **Seneschal never calls the emergency services** and never says that it has.

## Consequences

### Benefits

- One standard covers rooms, phone apps and, with a phone line, ordinary numbers.
- No call audio in Seneschal beyond spoken requests, so nothing new to protect.
- Works without Matrix, and without a cloud service unless a phone line is wanted.

### Costs

- Two-way calls need other firmware on each ESPHome satellite. VoIP Stack lists the Voice PE among
  its experimental profiles.
- Hanging up by voice needs a satellite whose wake word works during a call. Others use a button,
  and the panel warns of it.
- They depend on a young project outside Seneschal and Home Assistant.
- Calls outside the house to ordinary numbers need a paid line.
- Matrix calls need a companion of their own, and joining encrypted ones needs a trial.

## Alternatives Considered

### Matrix first

It needs a homeserver with call servers, and ESPHome devices cannot join its calls themselves.

### WhatsApp

Programs can call only through its Business platform, generally with each person's permission.

### Discord

Its documented voice support for bots is for a server's channels. No supported way for a bot to
ring a person was found.

### Audio through Seneschal

It would need its own media engine and echo cancellation, and would put private conversations
through the core.

### Calling the emergency services

A misheard phrase would place a false call, and a failed one would cost time while someone believed
help was coming.
