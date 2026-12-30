# ADR-034: Alarms and reminders live in a Home Assistant calendar

## Status

Accepted

Date: 2026-12-30; accepted 2026-12-30

## Context

"Wake me at seven" and "remind me to take the bins out tomorrow at eight" are among the first things that people
ask of a voice assistant. Seneschal has to answer that it keeps timers, but no alarms or reminders.

- Home Assistant has no alarms or reminders. Its timer lists are in memory, so an alarm for tomorrow would be
  gone after a restart, and until then it would count down among the timers of every display.
- An alarm must be there after any restart, repeat on some days of the week, and be left out for one morning. A
  reminder is for a day and a time, may repeat, is for somebody, and is heard in a room.
- People will want to see and change them without speaking: on a phone, and on the display by the bed.
- What is said once in a room where nobody is, is lost. A display can keep it until somebody has seen it.
- Seneschal stores no timers, so that every satellite and display shares one set
  ([ADR-008](ADR-008-timers-in-home-assistant.md)). The same is wanted here.
- Every satellite can ring for a timer, with its own sound and until somebody stops it. Nothing else in Home
  Assistant makes one ring: an announcement is said once.
- "Turn off the lights at ten" is asked for just as often. Home Assistant's agent can do something in ten
  minutes, with a timer, but not at a time.

Tried in December 2026 against Home Assistant's development version, as the user without administrator rights: a
[local calendar](https://www.home-assistant.io/integrations/local_calendar/) takes repeating events, one of
them can be moved or left out, and whoever follows the calendar is told of every change at once. It is kept on
disk. Home Assistant's own calendar page can edit all of it: the title, the time, the place and how it repeats.
Two alarms in such a calendar rang on two simulated satellites, each within a hundredth of a second of its time.

## Decision

1. **Alarms and reminders are events in one Home Assistant calendar** that the administrator chooses, such as a
   local one made for it. Seneschal stores none. Until one is chosen, the character says that it keeps none, as
   today. The panel offers to make a calendar during the one-time sign-in of a Home Assistant administrator.
2. **An event says in plain words what it is**, so that anyone can read, change or add one in Home Assistant, on
   a phone or on a display:
   - the title of an alarm is "Alarm", in the household's language, or a name that ends in it, such as "School
     alarm"; any other title is a reminder, and is what is said;
   - the name of a person before a colon is whom it is for: "Sam: take the bins out". The name of a character
     there makes it a request for later, which that character does: "Isabeau: turn off the lights";
   - the place is the room, or several. Without one it is for the whole home;
   - how it repeats is the calendar's own rule.
3. **An alarm rings as a timer of the satellite.** Shortly before its time Seneschal starts a timer on the list
   of a satellite in that room, which ends at that very time. It rings with the satellite's own sound, and is
   stopped as any timer is, on the satellite or on a display that shares its list. "Ten more minutes" is then a
   snooze.
4. **A reminder is said** by the character of the room, after the satellite's chime, and once more after two minutes
   unless somebody has answered.
5. **It also shows on the displays** of that room, or on every display when it is for the whole home. One answer is
   enough, by voice or by touch: it then goes from all of them, and is not said again. A display keeps what nobody
   answered, so that it is found later. In a room without a satellite it shows on the display alone.
6. **A display can show and change what is coming:** alarms, reminders and requests for later, apart from the
   household's calendars. It asks Seneschal, which alone reads and writes the calendar, so that an event means the
   same on every display and by voice. For this and for the last point, the Surface API gains messages of its own.
7. **A request for later is done as if somebody had said it in that room at that time**, with the same limits. It is
   tried when it is asked for, without running anything, so that what nobody would understand is said at once.
   At its time nothing is said of what was done, only of what did not work, and the answer to a question.
8. **What was missed.** What was due while Seneschal or Home Assistant was down is rung or said late, up to 15
   minutes for an alarm and up to an hour for a reminder, with the time that it was for. For a day, what is later
   than that still shows on the displays. A request for later is not done late: the character says that it was not
   done. The only thing that Seneschal keeps of its own is up to when everything has been done.
9. **Quiet times** (design 8) do not silence what names a room. What is for the whole home is not said in the
   rooms whose quiet time it is, and shows on their displays without a sound.
10. **Anyone may set, ask about and cancel them**, as with timers, by voice and on a display. The administrator can
    keep them off a display, or let it only show them. The name that a reminder carries is for the listener, and
    proves nothing ([ADR-006](ADR-006-speaker-identification.md)).
11. **Only this calendar is changed.** Other calendars are not for alarms, and what is on them is never rung or said
    unasked.

## Consequences

### Benefits

- Nothing to store, back up or migrate: Home Assistant keeps them, and shows and edits them on a phone.
- They outlive a restart of Seneschal and of Home Assistant.
- Repeating, leaving out one morning and moving one are the calendar's, in a standard form.
- Every kind of satellite can ring for an alarm from the first day, and a display that shares its list rings too.
- In a home with a display, a reminder that nobody heard is not lost.
- A display needs no access to the calendar, and no rules for what an event means.
- Home Assistant automations can start from the same events, such as lights before the alarm.

### Costs

- An administrator has to make or choose a calendar first.
- An alarm needs Home Assistant, Seneschal and the satellite to be up at that time. A satellite that keeps its own
  timers still rings once the timer has been started, which is about a minute before.
- Whoever can edit the calendar in Home Assistant can set an alarm for any room, and ask for anything there that
  a voice in that room could.
- An event that somebody names badly is a reminder instead of an alarm: it is said, and does not ring.
- In its last minute an alarm is among the timers, so "cancel all timers" cancels it too.
- What a reminder says stands in the calendar, for everyone who can see it, and on a display in its room until
  somebody answers it.
- The Surface API grows, and each display client has its part to build. Until then it shows an alarm as the timer that
  it becomes, and no reminders.

## Alternatives Considered

### Seneschal's own store

It would need no calendar, and could hold anything. But phones would need the admin panel to show and change them,
and backups, repeating rules and changes of the clocks would all have to be built. It would be a second place for
what a household plans.

### Displays that read the calendar themselves

A display that already shows Home Assistant's calendars could show, change and time these events too. But each display
would have to know how an event says what it is, in the household's language. A reminder that was answered by voice
would stay on its screen, one that was answered there would be said again, and two clocks would decide when it is
due.

### Only as events in a display's calendar

There would be nothing to build. But an alarm for every working day fills an agenda that is for what the household has
planned, nobody looks there for an alarm, and a reminder would not stand out when it is due.

### A to-do list with times

Home Assistant's local to-do list has a day and a time for each thing, and a reminder is close to something to do. But
nothing on such a list repeats, many lists have no times, and an alarm is no task.

### Timers for the whole time

An alarm as a timer of nine hours would ring even if Seneschal were down. It would be lost when Home Assistant
restarts, would show as a running timer everywhere, could not repeat, and "cancel all timers" in the evening
would cancel it.

### Announcements that repeat until stopped

They work on every satellite, but in the character's voice instead of an alarm's sound, and only a spoken "stop" could
end them. A satellite that rings for a timer has its own ways, such as the wake word or a button.

### Automations in Home Assistant

They can do all of this at a time of day, but only an administrator can make one, and each alarm would be one.
