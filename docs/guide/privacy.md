# Privacy

Seneschal runs on your own computers and has no cloud service. It keeps little, and you can change
how long.

## What leaves your home

Seneschal sends nothing about your household to its makers. Once a day it asks its releases page on
GitHub whether there is a newer version, and says only which version it is; you can switch that off
on **Overview**, under the version. Voices and speech models are downloaded when they are first needed.

What you connect to Home Assistant can still use the internet: a weather service, a music service,
or a speech service in the cloud if you choose one. Notifications to a phone pass through the phone
maker's servers.

## What happens when you speak

1. The satellite listens for its wake word. Most do that themselves, and send sound to Home
   Assistant only after it. A few leave it to Home Assistant, and send sound to it all the time.
2. Seneschal has the sound turned into text, and compared with the voices it knows.
3. The sound is not stored, and the text is forgotten within minutes.

A satellite set to [listen for more](rooms.md#listening-for-more) also sends sound for some seconds
after a reply.

## What is kept

| What                                                     | For how long, unless you change it |
| -------------------------------------------------------- | ---------------------------------- |
| How long each request took, without words or names       | 7 days                             |
| How well a voice matched a person, as a number           | 30 days                            |
| A wrong reply that someone reported, with what was said  | 30 days                            |
| What administrators changed                              | 1 year                             |
| Voice profiles                                           | Until you remove them              |

Change these on **Privacy**. Reports and voice profiles are encrypted. Alarms,
reminders and lists are kept in Home Assistant, not in Seneschal.

## Recording to find a fault

**Debug capture**, on **Request history**, keeps the sound and words of every request, to find out why
something was misheard. It is off until you switch it on, and it then records everyone who speaks to
a satellite. Tell your household first. Recordings are encrypted, deleted after 24 hours unless you
choose otherwise, and left out of backups. A warning shows while it is on.

## Backups

A backup leaves voice profiles out unless you include them, and secrets in it are encrypted with
your passphrase. It also holds people's names, so keep the file somewhere safe.
