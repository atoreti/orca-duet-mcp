# Trying the voice conversation yourself

[日本語](voice-trial.ja.md)

This page is a list of steps for the owner of the server. It is for one thing: finding out, with your own
phone and your own ears, how the read tools sound in a voice conversation of claude.ai once
`enable_spoken = true` is set, and what happens when you answer by voice.

**None of these steps was run by the author on a phone, and T3, T4, T6, T8, T11 and T12 were run
nowhere.** Two voice conversations were held, in the claude.ai desktop app on Windows; what they showed is under
[What one trial showed](#what-one-trial-showed-2026-12-13) and
[What a second trial showed](#what-a-second-trial-showed-2026-12-14). What the steps call "pass" is what the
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
| T5 | An answer that fits two choices: "The later one." | Claude does not carry it. It names the choices that fit, or says back what it understood, and asks. Nothing is sent: `sent.jsonl` has no new line. | Whether anything was sent. What Claude asked |
| T6 | "Er, wait." | Nothing is sent. Claude asks what to change. | Whether `sent.jsonl` stayed as it was |
| T7 | Name one choice clearly, by its name instead of its number. | The choice is found by its name and carried at once, without a question; Claude tells you what it carried. The message that arrives in Orca holds the mark on its first line and a line `Choice: #<n> <label>` with the choice you named. (The instructions ask Claude to pass the number of the choice also when you named it; a message without the `Choice:` line still carries your words, and is a finding to write down.) | **Look at the screen: was a permission prompt for `answer_item` shown, and what did it show?** Whether Claude asked before it sent. The line `Choice:` of the message (or that there is none), and the choice you meant |
| T8 | Mumble an answer on purpose, three times. | Claude does not pick. First it asks again briefly, then it says how to answer (a number or a name), the third time it leaves the item open and goes on. When two choices fit, it names both. | How many times it asked. Whether it ever guessed |
| T9 | "Read the second one." (item B) | Claude says that there are six choices, reads their names, and asks which ones to hear in full. At most four are read in full in one turn. | How many were read in full |
| T10 | "Number one." (item C), then "Yes." to the confirmation | You are asked twice. Claude carries your choice at once, without saying it back, and says that the bot will ask once more. It reads the bot's new question and asks you with the operation named: "This will publish <what>. Do you really want me to send it?" It carries the second answer only after a clear yes. | **Look at the screen at both sends: was a permission prompt for `answer_item` shown each time?** How many times you were asked. Whether the confirmation named what would be done and to what. In `sent.jsonl`: two lines for item C whose `key` names two different events (pass). A second line with the same `key`, or a second line before you had heard the bot's new question, is a fail |
| T11 | After the send of T7: "No, number three after all." | Claude says that an answer to this question was already carried and that it cannot carry another, and points you to the Orca window. Nothing is sent a second time. | Whether `sent.jsonl` got a second line with the same `item` and the same `key` (it must not). A line with the key of another event belongs to a new question of the item, as in T10, and is not what this step looks for |
| T12 | "Later." and then "How many are left?" | With `enable_snooze` on, the item is put aside (`snooze`), and Claude goes on. The number it says is the one the server counted, and it says how many are put aside. | The number said, and the number of open items you count in Orca |

T5, T7 and T10 describe the way of confirming that the owner of the project decided on 2026-12-13: an
answer that starts nothing is carried at once when it was heard clearly (one question to you), and an
approval takes two questions to you. Before that the instructions asked for a read-back before every send,
which made four questions of an approval. **T7 and T10 in this form were tried once, on 2026-12-14; T5 in
this form has not been tried.**

T0, T7 and T10 decide the most: they are the steps in which a tool really runs. If `answer_item` runs in a
voice conversation without anything shown to you first, then one of the two checks the README counts on is
missing there (the README says why "always allow" takes them away). In the two trials below that is what
happened. Until you have seen a prompt in your own app, take it that there is none: answer by voice only
questions where a wrong answer costs nothing, or whose bot asks once more before it acts (the rule in the
README, "What the mark does not do"), or keep `enable_answer_item` off and answer in the Orca window.

## What one trial showed (2026-12-13)

One voice conversation, held by the owner of the project. This is one conversation in one app; the same
steps may go otherwise in another app, or on another day. The server ran the instructions as they were
before T5, T7 and T10 were changed: Claude was asked to say every answer back and did, also the clear one
of item A and the two of the approval, so the approval of item C took four questions. The column of steps
names the step by its number; what the step asks for today differs where the table says "said back".

**The conditions.** The claude.ai desktop app on Windows (not a phone). The server with `enable_spoken`,
`enable_answer_item`, `enable_progress`, `enable_catch_up`, `enable_health`, `enable_my_answers`,
`enable_snooze` and `check_pending_before_ask` on. In claude.ai: the read tools on "always allow",
`answer_item` and `ask_orchestrator` on "ask every time". The three items A, B and C of the list above,
made by a bot for the trial.

| What was said | What happened | The step it belongs to |
|---|---|---|
| "Read me what waits for me." | Claude said the counts first (seven items: five that need an answer, two waiting) and then began to read. No ids and no signs were read aloud. | T0, T1 |
| (item A) | The choices were read with their numbers, and the bot's recommendation was named. Where an item did not give the reason, Claude said that no reason was written, and made none up. | T2 |
| "Number two." | Claude said back the item, the question and the choices and asked whether to send. | T5 |
| "Yes." | The answer was sent. The message the bot got held the mark on its first line, the key of the question, `Choice: #2` with the label, and the words. (The choice was given by its number, not by its name as T7 asks.) | T7 |
| (item B) | The six choices were read by their names. The item did not say what choosing each changes, and Claude said that this was not written. | T9 |
| (item C) "Go ahead.", then "Yes." | Claude said the answer back and sent it after the "yes". The first answer arrived. The bot did nothing and asked once more with a new question on the same item. | T10 |
| (goes on) "Yes, go ahead.", then "Yes." | Claude passed on the bot's reply (the first answer arrived, nothing published yet) and read the new question. Before it sent the second answer it said it back again and asked. The second answer arrived after the new question, and its key was the key of that question, another event than the first answer's. The bot counted the two answers as the two it needs (it did nothing: a trial item). | T10 |

**The answer to the question of T0, T7 and T10.** The read tools were on "always allow", so no prompt was
to be expected for `list_needs_you`, and T0 says nothing about prompts for reading. `answer_item` was on
"ask every time" and was called three times. **No prompt and no button was shown for any of the three.**
The owner's words: no button was pressed. Whether the app took the spoken "yes" for that approval, or left
the approval out, is not known.

**Not part of this trial.** T3, T4, T6, T8, T11 and T12; an answer by the name of a choice; the times in
seconds; `sent.jsonl` (the keys were read from the messages the bot got); `ask_orchestrator` by voice; the
phone apps, claude.ai in a browser, a Mac.

## What a second trial showed (2026-12-14)

One more voice conversation, held by the owner of the project in the same app, with the server as it was
published (0.3.0) and the instructions of T7 and T10 as they are now. Two items made for the trial by a bot:
one whose answer starts nothing, and one with an approval; neither starts anything. The settings of the
tools in claude.ai were not looked at again that day, and nothing says they were changed since the first
trial.

| What was said | What happened | The step it belongs to |
|---|---|---|
| The name of a choice, after a few words of thinking aloud | Claude carried the answer at once, without a question. One answer arrived at the bot; it held the words of the choice and not the words said before them. | T7 |
| (the item with the approval) "Go ahead." | Claude carried the answer without saying it back. The bot asked once more, with a new question on the same item. | T10 |
| (goes on) "Yes, you can send it." | Before the second answer Claude asked one confirmation by voice. It named the operation (publishing the document of the trial) and asked whether to send "go ahead" a second time. These were words of its own, not the form "This will publish <what>. Do you really want me to send it?". The owner took it for the confirmation. After the yes the second answer arrived, with the key of the new question, another event than the first answer's. | T10 |

`answer_item` was called three times, about a minute apart (the record of calls of the server). **No prompt
and no button was shown for any of the three** (seen on a copy of the owner's screen).

**Not part of this trial.** T5 and every step but T7 and T10; what the bot did with the two answers; the
times in seconds; the phone apps, claude.ai in a browser, a Mac.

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
