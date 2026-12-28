# Satellites

A Home Assistant Voice PE, and Linux Voice Assistant from
[the satellite deployment](../../packaging/satellite/README.md) on a host with a microphone and
speaker, such as a display hub. Start with [the preparation](README.md#before-each-checklist). Run it
once for each kind of satellite.

## Setting up a Linux computer

- [ ] On a kiosk that has never had the satellite, [the setup](../../packaging/satellite/README.md)
      finishes, and Home Assistant discovers the device and accepts its key.
- [ ] The display's own sound still plays, and changing its speaker keeps both it and the satellite
      heard.
- [ ] The same without Docker (`--without-docker`), on a computer that never had Docker.
- [ ] Without Docker, `--update` to another version and `--back` both leave it answering.
- [ ] After the kiosk restarts, and after the computer restarts, the satellite answers within two
      minutes with nobody touching it.

## Wake words and characters

- [ ] The **Devices** page lists the satellite, in its room.
- [ ] It sets two wake words and two characters, and says that the satellite agrees.
- [ ] From 3 m in a quiet room, each wake word works 9 times out of 10, and its own character answers,
      each in its own voice (criteria 1 and 2).
- [ ] The same with a television or music on in the room. Record how many times out of 10.
- [ ] In an hour of television, note how often it wakes by itself.

## Requests

- [ ] "Turn on the lights" acts on the satellite's own room.
- [ ] "Set a timer for five minutes" starts on this satellite and rings here; from another room, "set
      a timer in the kitchen for ten minutes" starts on the kitchen's (criterion 4).
- [ ] When a character asks which room, the satellite keeps listening, and the answer works.
- [ ] A long reply is spoken to its end, with no clicks or gaps.
- [ ] "Stop" ends a ringing timer.

## People

- [ ] A person enrols by repeating the prompted sentences to the satellite, and is then greeted by
      name.
- [ ] Of 20 short commands by each enrolled person from 3 m, record how many are recognised, how many
      are unknown, and how many are taken for someone else. The last should be none.
- [ ] Someone who is not enrolled is never taken for a person who is, in 20 commands (criterion 3).

## With a display client

- [ ] The display shows the answering character within 100 ms of the satellite's state changing.
- [ ] The portrait speaks while the reply is heard. Set the offset on the **Display clients** page and
      record it (criterion 6).
- [ ] The display's media gets quieter while the satellite listens and speaks.

## Results

| Date | Version | Satellite             | Wake, quiet | Wake, with TV | Known, unknown, wrong | Offset | Passed | Notes       |
| ---- | ------- | --------------------- | ----------- | ------------- | --------------------- | ------ | ------ | ----------- |
|      |         | Voice PE              |             |               |                       |        |        | Not yet run |
|      |         | Linux Voice Assistant |             |               |                       |        |        | Not yet run |
