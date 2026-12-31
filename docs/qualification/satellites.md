# Satellites

A Home Assistant Voice PE, and Linux Voice Assistant from
[the satellite deployment](../../packaging/satellite/README.md) on a computer with a microphone and
speaker. Start with [the preparation](README.md#before-each-checklist). Run it once for each kind of
satellite.

## Setting up a Linux computer

- [ ] On a kiosk that has never had the satellite, [the setup](../../packaging/satellite/README.md)
      finishes, and Home Assistant discovers the device and accepts its key.
- [ ] The display's own sound still plays, and changing its speaker keeps both it and the satellite
      heard.
- [ ] After the kiosk restarts, and after the computer restarts, the satellite answers within two
      minutes with nobody touching it.

## Wake words and characters

- [ ] The **Rooms and satellites** page lists the satellite, in its room.
- [ ] It sets two wake words and two characters, and says that the satellite agrees.
- [ ] From 3 m in a quiet room, each wake word works 9 times out of 10, and its own character answers,
      each in its own voice (criteria 1 and 2).
- [ ] The same with a television or music on in the room. Record how many times out of 10.
- [ ] In an hour of television, note how often it wakes by itself.
- [ ] Said in one breath, with no pause after the wake word, 9 of 10 requests are heard from their first
      word.

## Requests

- [ ] "Turn on the lights" acts on the satellite's own room.
- [ ] "Set a timer for five minutes" starts on this satellite and rings here; from another room, "set
      a timer in the kitchen for ten minutes" starts on the kitchen's (criterion 4).
- [ ] When a character asks which room, the satellite keeps listening, and the answer works. So it does
      after "what did you say?", which has the question asked again.
- [ ] Set to **Listen for more**, two requests in a row need the wake word once. Say nothing after the
      second: record how long music stays quiet and whether the satellite makes a sound of its own.
- [ ] The same with people talking or a television on in the room, for an hour of ordinary use: record how
      often it answers something that nobody asked it.
- [ ] A long reply is spoken to its end, with no clicks or gaps.
- [ ] "Stop" ends a ringing timer.
- [ ] Linux Voice Assistant: a timer that runs while Home Assistant restarts still rings, and "stop"
      ends it.

## People

- [ ] A person enrols by repeating the prompted sentences to the satellite, and is then greeted by
      name.
- [ ] Of 20 short commands by each enrolled person from 3 m, record how many are recognised, how many
      are unknown, and how many are taken for someone else. The last should be none.
- [ ] Someone who is not enrolled is never taken for a person who is, in 20 commands (criterion 3).

## With a display client

Any display will do. Without one, run
[the Surface SDK's example](../../protocol/surface/examples/client.mjs) on any computer, paired with this
satellite: it prints what a display would show.

- [ ] "Open the pancake recipe" opens it on the display, and "start the timer" starts the timer that
      the display offers (criterion 5).
- [ ] The display shows the answering character within 100 ms of the satellite's state changing.
- [ ] The character is shown as speaking while the reply is heard. Set the offset on the **Display
      clients** page and record it (criterion 6).
- [ ] The display's media gets quieter while the satellite listens and speaks.
- [ ] With a display that can end its satellite's listening and the setting left on **Automatic**, the
      satellite listens for more after a reply, and stops after five seconds when nobody speaks. Someone who
      begins in the fifth second is heard to the end.

## Results

| Date | Version | Satellite             | Wake, quiet | Wake, with TV | Known, unknown, wrong | Offset | Passed | Notes       |
| ---- | ------- | --------------------- | ----------- | ------------- | --------------------- | ------ | ------ | ----------- |
|      |         | Voice PE              |             |               |                       |        |        | Not yet run |
|      |         | Linux Voice Assistant |             |               |                       |        |        | Not yet run |
