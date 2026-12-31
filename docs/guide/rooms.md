# Rooms and satellites

A satellite is what hears you and speaks: a Home Assistant Voice Preview Edition, for example, or [a
Linux computer with a microphone and a speaker](../../packaging/satellite/README.md). Add it to Home
Assistant first. It then appears on Seneschal's **Rooms and satellites** page.

## Which room it is in

Put each satellite in an area in Home Assistant. That is how "turn on the lights" means the lights
where you are. The room comes only from the satellite that heard you. Seneschal does not track
anyone.

You can choose another room on **Rooms and satellites**, but that counts only for what Seneschal does itself.
Setting the area in Home Assistant is better.

## Who answers

For each wake word of a satellite, choose the character that answers, then **Apply**. A satellite
with two wake words can have two characters. To keep a character to some rooms, give its wake word
only to the satellites there.

Some satellites have their wake word set on the satellite itself; the page says so.

## Listening for more

**After a reply** decides whether you can go on without the wake word:

| Choice                 | What happens                                                                                          |
| ---------------------- | ----------------------------------------------------------------------------------------------------- |
| Automatic              | It listens where a display beside the satellite can end the wait, and not while something plays there |
| Listen for more        | It always listens. Without such a display, that is up to 15 seconds, with any music turned down       |
| Do not listen for more | You say the wake word before each request. A question still waits for its answer                      |

What it does not understand while it listens like this is neither answered nor kept.

## Quiet times

On **Messages and help**, set when a room should be left alone. It then takes no messages or
questions, and timers that ring everywhere leave it out. A call for help is still heard, and so is a
timer set to ring in that room.

## If Home Assistant restarts

Home Assistant forgets running timers when it restarts, and most satellites then no longer ring for
them. Alarms and reminders are safe, because they are in a calendar.
