# What you can say

Say the wake word, then what you want, in your own words. The examples here are only some of the
ways to say each thing. Seneschal understands English.

If you are not in the room where it should happen, name the room: "play some jazz in the kitchen".

## How a conversation goes

- **It asks when it needs to know.** "Set a timer" is answered with a question. Reply without the
  wake word.
- **Ask for several things at once:** "turn off the lights and play some jazz".
- **Take it back.** "Never mind" ends a conversation. "Undo that" puts back what was just done,
  where that is possible.
- **Hear it again.** "Say that again" works for five minutes after a reply.
- **Go on without the wake word.** Where a satellite is set to listen for more, you can go on for a
  few seconds after a reply. [Rooms and satellites](rooms.md#listening-for-more) says how to set it.
- **Stop a sound.** "Stop" ends a ringing alarm or timer first, and otherwise what is playing.

## The home

- "Turn on the lamp", "set the heating to 20", "is the back door locked?"
- "Dim the lights", "a bit brighter", "make the lights warmer", "it's too dark in here"
- "Turn the heating up", "it's too cold", "turn the fan down"
- "Turn it off again", "make it red", "set it to 50 percent", for what you just spoke of
- "Turn everything off", "turn off everything in the house"
- "Turn off the lights at ten", "turn off the fan in half an hour"

"Everything" is the lights and fans that are on, and what plays. Heating, sockets and switches stay as they are. For
the whole house, the character says how much is on and asks first.

How far one "brighter" or "warmer" goes is set in the devices skill's settings on **Skills**.

Home Assistant carries out most of these, for whatever you have exposed to Assist there. Names and
rooms are the ones you gave them in Home Assistant. The **Phrases** page lists what Home Assistant
understands, and says what a sentence of yours would do.

## Time, timers, alarms and reminders

- "What time is it?", "what's the date?", "what's the time in Tokyo?"
- "How many days until Christmas?", "how long until six o'clock?", "when is Easter?"
- "Set a pasta timer for ten minutes", "how long is left on the pasta timer?", "add two minutes to
  the pasta timer", "cancel all timers"
- "Wake me at seven every weekday", "move my alarm to half past seven", "no alarm tomorrow"
- "Remind me to put the bins out at eight tonight", "remind Sam to feed the cat at six"
- "What alarms are set?", "what reminders do I have?"
- "Play the radio at eight every morning"

Where a time could be morning or evening, the character may ask which you mean.

Alarms, reminders and requests for later are kept in a calendar in Home Assistant, which the
**Setup** page makes. Without one there are only timers.

## Calendar and weather

- "What's on the calendar tomorrow?", "add dentist on Friday at three to the calendar"
- "What's the weather like tomorrow?", "will it rain this afternoon?", "do I need an umbrella?"

No calendar is read out until you choose it, in **Calendar** on **Skills**. One
can be for everyone, or private to one person and read out only when their voice is recognised.

## Lists, meals and recipes

- "Add milk and eggs to the shopping list", "what's on the shopping list?", "take milk off the
  shopping list"
- "What's on my list?", for the list chosen for you in **Lists** on **Skills**
- "What's for dinner tonight?", "find a recipe for lasagne", "put lasagne on the meal plan for
  Friday"

Lists are Home Assistant's to-do lists. Meals and recipes need [Mealie](https://mealie.io) in Home
Assistant. Switch **Recipes** on, on **Skills**.

## Music

- "Play some jazz", "play the album Kind of Blue in the kitchen", "put the radio on"
- "What's playing?", "I love this song", "move the music to the study"
- "Carry on with my book", "stop the music in half an hour"
- "Pause", "next", "turn it up", "volume five"

Finding music needs [Music Assistant](https://www.music-assistant.io) in Home Assistant. Switch
**Music** on, on **Skills**, then choose speakers on **Music**. Pausing and volume work without it.

## Messages between rooms

- "Tell the kitchen dinner is ready", "tell everyone we're leaving"
- "Ask the study if they want tea": the answer is brought back to you.
- "Tell them I'm coming": answers the last message.

Seneschal does not know who is where, so for a message to a person it asks which room they are in.
On **Messages and help** you can set quiet times, when a room takes no messages.

## Asking for help

"Call for help" tells every other satellite that help is needed, and in which room. It can also
notify phones that you choose on **Messages and help**. You have ten seconds to say "cancel". After
that, "false alarm" tells everyone.

**This is not an alarm system, and it never calls the emergency services.** It needs power, the
network and speech recognition to work. In danger, ring from a phone.

## Sums, chance and small talk

- "How many grams in four ounces?", "what's 15 percent of 80?"
- "Flip a coin", "roll two dice", "pick a number between one and ten"
- "Tell me a joke", "who am I?"

## When it gets something wrong

Say **"that's not what I meant"**. The character asks what it should have done, and the request is
listed on the **Feedback** page. From there the administrator can try it again, or give the words a
meaning.

## Your own phrases

On the **Phrases** page the administrator can:

- give a phrase a meaning: "make it cosy" for "activate the cosy scene";
- add small talk: what someone might say, and what to answer.

For several actions at once, make a scene or a script in Home Assistant and give the phrase that
meaning.

## What it will not do

Seneschal does not itself move locks, alarm panels, blinds, garage doors, gates or valves, or run
scripts, unless the administrator allows it in **Home control** on **Skills**. Home Assistant
follows its own list: **anything exposed to Assist there can be controlled by anyone who can speak
to a satellite.** Do not expose a lock that a visitor, or a voice through a window, should not open.
