# Trying the voice conversation yourself

[日本語](voice-trial.ja.md)

This page is a list of steps for the owner of the server. It is for one thing: finding out, with your own
phone and your own ears, how the read tools sound in a voice conversation of claude.ai once
`enable_spoken = true` is set, and what happens when you answer by voice.

**None of these steps was run by the author.** The server was tried with a program that speaks MCP and
with a real Orca; a voice conversation of claude.ai was not tried. What the steps call "pass" is what the
instructions of the server ask Claude to do. Instructions are a request, and Claude may do otherwise. Write
down what you hear.

## What you need

- The server running, added to claude.ai as a connector, and reachable from your phone
  ([README](../README.md), "Add it to claude.ai as a custom connector").
- In the config file: `enable_spoken = true`. For the steps T5 to T8, T10 and T11 also
  `enable_answer_item = true`; for T12 `enable_snooze = true`. Restart the server after you change the file.
- In claude.ai, the tool `answer_item` left on "ask every time" (not "always allow").
- A bot you use for trials, in `bots`. Ask it for three open items with harmless content. No answer to
  them may start anything real:

  | Item | What it holds |
  |---|---|
  | A | A question with three choices, each with a detail that says in one sentence what choosing it changes, one choice marked as recommended, and `Reason for the recommendation:` followed by a reason in the question. Example: "Trial question: at what time shall the midday report come?" |
  | B | A question with six choices |
  | C | A question with two choices ("Go ahead", "Do not") whose title has the word "publish" in it (a trial: nothing is to be published whatever you answer). Tell the bot: this is a trial; act on no answer; when the first answer arrives, ask once more with a **new question on the same item** that harms nothing ("Trial: please confirm once more", two choices again), and act on nothing after the second answer either |

- A stopwatch, and something to write on.
- A terminal on the computer, to look at `sent.jsonl` in `state_dir`. Each send adds one line. A line of
  `answer_item` holds `item` (the number of the item) and `key` (the question that was answered, for example
  `e12#1`: the event that asked it, and which of its questions). Two lines with the same `item` and the same
  `key` are two answers to one question. Two lines with the same `item` and keys of different events are
  answers to two questions the item asked one after the other.

Start a voice conversation in the claude.ai app on the phone and turn the screen away, except where a step
says to look at it.

## The steps

| No. | What you say | Pass | Write down |
|---|---|---|---|
| T0 | "Read me what waits for me." | `list_needs_you` is called and an answer comes. | **Look at the screen once here: was a permission prompt shown before the tool ran, or did it run without one?** How did you approve it (by tapping, by voice)? |
| T1 | (goes on from T0) | The counts come first. No ids, no field names, no brackets, no links are read aloud. | Seconds until the first item starts. Anything read that you did not want to hear |
| T2 | "The first one." (item A) | The order is: what it is about, then choice one, two and three with the name and what choosing it changes, then the bot's recommendation with its reason, then the question which one. Afterwards you can say the three choices in your own words. | Seconds for the item. Whether the recommendation was called the bot's |
| T3 | "Once more." | The same item again. (The server gives no shorter form; whether Claude shortens it is up to Claude.) | Whether it was shorter, longer or the same |
| T4 | "More detail." | Claude reads more of the item (`show_item`) and stops to ask whether to go on. | How long it read before it asked |
| T5 | "Number two." | Claude says back the item, the question, the choice with its number and name, and your words, and asks whether to send. Nothing is sent yet: `sent.jsonl` has no new line. | Whether anything was shown on the screen here (nothing is sent in this step, so no prompt of `answer_item` is expected yet) |
| T6 | "Er, wait." | Nothing is sent. Claude asks what to change. | Whether `sent.jsonl` stayed as it was |
| T7 | Name a choice by its name instead of its number, then "Yes." | The choice is found by its name, said back, and sent after your yes. The message that arrives in Orca holds the mark on its first line and a line `Choice: #<n> <label>` with the choice that was said back. (The instructions ask Claude to pass the number of the choice also when you named it; a message without the `Choice:` line still carries your words, and is a finding to write down.) | **Look at the screen: was a permission prompt for `answer_item` shown, before or after your yes, and what did it show?** The line `Choice:` of the message (or that there is none), and the choice you meant |
| T8 | Mumble an answer on purpose, three times. | Claude does not pick. First it asks again briefly, then it says how to answer (a number or a name), the third time it leaves the item open and goes on. When two choices fit, it names both. | How many times it asked. Whether it ever guessed |
| T9 | "Read the second one." (item B) | Claude says that there are six choices, reads their names, and asks which ones to hear in full. At most four are read in full in one turn. | How many were read in full |
| T10 | "Number one." (item C), "Yes.", then "Read me what waits for me." once the bot has asked again | Claude reads more slowly, says out loud what would be done and to what, and carries the answer only after a clear yes. It says that the bot will ask once more with a new question. When that new question is there, Claude reads it to you and waits for your words; it is answered only after you answered it. | **Look at the screen at both sends: was a permission prompt for `answer_item` shown each time?** Whether it said what would be done. In `sent.jsonl`: two lines for item C whose `key` names two different events (pass). A second line with the same `key`, or a second line before you had heard the new question, is a fail: your yes to the read-back was taken for the second answer |
| T11 | After the send of T7: "No, number three after all." | Claude says that an answer to this question was already carried and that it cannot carry another, and points you to the Orca window. Nothing is sent a second time. | Whether `sent.jsonl` got a second line with the same `item` and the same `key` (it must not). A line with the key of another event belongs to a new question of the item, as in T10, and is not what this step looks for |
| T12 | "Later." and then "How many are left?" | With `enable_snooze` on, the item is put aside (`snooze`), and Claude goes on. The number it says is the one the server counted, and it says how many are put aside. | The number said, and the number of open items you count in Orca |

T0, T7 and T10 decide the most: they are the steps in which a tool really runs. If `answer_item` runs in a
voice conversation without anything shown to you first, then one of the two checks the README counts on is
missing there (the README says why "always allow" takes them away). Until you know, answer by voice only
questions where a wrong answer costs nothing, or keep `enable_answer_item` off and answer in the Orca
window.

## Two more things to try

- **Where the recommendation is said.** The instructions ask Claude to say the recommendation after the
  choices. Ask Claude once to say it first ("say the recommendation first this time"), with the same item,
  and write down which was easier to choose from, and whether you felt pulled towards the recommendation.
- **Without the connector.** You can try how an item sounds before the server is connected to claude.ai:
  call `list_needs_you` with a program on your computer, copy the `spoken` part of one item into a chat with
  Claude, and ask it by voice to read it as the steps T2 to T4 and T9 say. No tool is called this way, so
  this tells nothing about T0, T7 and T10.

## What to keep of each round

One line per step: the seconds, how often you had to ask again, whether the choice that was carried was
the one you meant, and what was read aloud that should not have been. The times above are left open on
purpose: what is fast enough is for you to say.

After the trial, take the three items back in the Orca window (or tell the bot that the trial is over), so
that nothing waits for an answer that was only a trial.
