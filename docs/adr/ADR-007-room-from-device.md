# ADR-007: Room from the device, nothing else

## Status

Accepted

Date: 2026-12-13; accepted 2026-12-16

## Context

The project must not rely on internal cameras, per-room presence or device tracking, and must
not encourage them. Requests must still know their room ("turn on the lights", "set a timer
here"). Home Assistant's conversation request carries the device ID and satellite ID of the
satellite that heard it, and since HA 2026.12 HA's own agent prefers entities in that device's
area.

## Decision

- The room of a request is the Home Assistant area of the device in the conversation request
  (the satellite), read from HA's device, area and floor registries and kept current over the
  WebSocket API. An administrator may override a device's room in Seneschal; the override applies
  to Seneschal's own tools, while requests delegated to HA use HA's area.
- A room named in the request is an argument ("in the kitchen"), not the speaker's location.
- With no device room and no named room, a skill that needs one asks, keeping the conversation
  open for the answer.
- Seneschal has no module kind for presence or location, and skills may not read presence or
  tracking entities to infer the speaker's room.

## Consequences

### Benefits

- Private by design; easy to explain to a household.
- Works the same for every satellite, and agrees with HA's own area awareness.

### Costs

- A text request from the phone has no room unless it names one.
- A satellite hearing someone in the next room answers for its own room.
- A room override in Seneschal and a different area in HA can disagree for delegated requests;
  the panel says so when an override is set.

## Alternatives Considered

### Presence sensors or BLE tracking

Excluded by the project's boundary.
