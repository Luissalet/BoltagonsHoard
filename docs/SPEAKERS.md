# Who is speaking

Boltagon tells the voices of a call or a recording apart, says who each one may be and keeps what each person sounds like
in one place for the whole family. It needs no graphics card and, once the model is fetched, no internet.

## Install

`python -m boltagon_hoard.speech_models` fetches what is missing, or `POST /api/speech/models/speakers/install` from the
page and the agents. The Python packages are in the `speakers` extra (`pip install ".[speakers]"`): `onnxruntime` and `av`.

| Piece | Model | Licence | Size |
|---|---|---|---|
| Who sounds at each moment, up to eight voices | Nemotron 3 Diarization (NVIDIA), int8 ONNX published by k2-fsa | OpenMDW 1.1 | 104 MB |
| What a voice sounds like | CAM++ `zh_en_16k-common_advanced` (3D-Speaker), ONNX published by k2-fsa | Apache 2.0 | 28 MB |

`BOLTAGON_SPEAKERS_DIR` moves the models and `BOLTAGON_SPEAKERS_THREADS` sets the processor threads (up to four by default).
The models are opened with the first sound and closed five minutes after the last.

## How it works

1. **Live.** Sound is read in stretches of four seconds with 0.64 s of look-ahead, next to a memory of how each voice
   sounded, so a turn is known 4.6 s after it is said. When the computer falls behind, it catches up in longer, cheaper
   stretches: nothing is skipped.
   In the first three minutes the start is gone over again four times, a little with each new piece of sound: with little
   heard the network may take two people for one, and it would keep that mistake.
2. **One voice, one person.** Every stretch where a voice sounds alone gets a print, 192 numbers. Two voices that sound
   alike and never speak at once are one person who came back; a slot that starts to sound like somebody else is cut there.
3. **Once more at the end.** The whole conversation is read again in stretches of 27 s, knowing how it went on. Names and
   voice ids keep their place.
4. **Who said each line.** Words go to the voice that sounds while they are said. Changing in the middle of a phrase costs
   more than after a full stop, so a «yes» in passing does not cut it. A line of several people comes back in parts.
5. **Known people.** A name given once is remembered with its print. Next time the voice comes with the name and how far it
   can be trusted; below 90 % it is a question, and so it is when two known people sound almost the same. With less than four seconds of voice nobody is recognised. What is kept of
   a person is how they sound in the whole conversation, not in the first minute.

Sound is only in memory, at most six hours after the end. Prints are in `data/speakers/people.sqlite3`; deleting a person
overwrites them on disk.

## Measures

Diarization error (missed, invented and mixed-up speech over all speech; overlaps counted, no tolerance) and, in brackets,
with 0.25 s of tolerance at each change. *One voice* is what a call without separation gives. AMI is ten minutes of each
real meeting; the rest are conversations of five minutes built from read speech (Multilingual LibriSpeech in Spanish,
LibriSpeech in English, both CC BY 4.0), each person with their own room, microphone and codec.

| Conversation | People | One voice | Separated | Mixed up |
|---|---|---|---|---|
| AMI EN2002a, real | 4 | 54.1 (51.0) | 16.0 (10.3) | 1.8 |
| AMI ES2004a, real | 4 | 59.2 (55.0) | 21.1 (15.1) | 1.2 |
| AMI IS1009a, real | 4 | 44.6 (42.2) | 24.1 (17.5) | 7.1 |
| AMI TS3003a, real, one person talks nearly all the time | 4 | 3.4 (1.1) | 19.0 (15.8) | 0.3 |
| Spanish, clean | 2 | 47.7 (46.7) | 23.3 (4.3) | 1.5 |
| Spanish, noise 18 dB | 3 | 55.3 (53.2) | 11.7 (3.4) | 0.2 |
| Spanish, telephone | 3 | 50.2 (45.1) | 13.1 (2.6) | 0.4 |
| Spanish, reverberant rooms | 4 | 61.8 (62.6) | 9.9 (1.6) | 0.5 |
| Spanish, one by telephone | 4 | 67.5 (65.7) | 10.4 (0.7) | 0.1 |
| Spanish, echo and noise | 5 | 64.2 (66.7) | 25.0 (5.2) | 0.1 |
| Spanish, cuts | 6 | 77.3 (76.3) | 17.6 (3.5) | 0.1 |
| Spanish, noise 20 dB | 7 | 65.3 (63.5) | 14.4 (2.6) | 1.3 |
| Spanish, echo, noise, telephone, cuts and rooms | 5 | 69.9 (69.5) | 16.0 (2.5) | 0.2 |
| English, telephone | 2 | 47.8 (45.2) | 13.4 (1.1) | 0.1 |
| English, noise 8 dB | 3 | 63.1 (61.4) | 18.2 (1.5) | 0.3 |
| English, clean | 4 | 53.3 (48.8) | 12.0 (1.1) | 0.1 |
| English, rooms and noise | 5 | 66.8 (65.4) | 12.8 (0.9) | 0.3 |
| English, cuts | 6 | 68.2 (66.1) | 10.8 (1.2) | 0.2 |
| English, everything at once | 7 | 75.8 (74.4) | 16.1 (2.3) | 0.7 |
| Spanish and English | 4 | 66.6 (66.9) | 14.2 (1.5) | 0.4 |

When two people speak at once (264 s in the built conversations, 247 s in AMI), both are heard as who they are 80 % and 67 %
of that time, and at least one of them 100 % and 97 %.

Joining by print is what brings «one by telephone» from 24.6 (five voices) to 10.4 (four). On Linux ARM64 with four
threads an hour of sound takes 83 s in the second pass and 263 s live, with up to 480 MB while it works. Through the
service, a call played in real time is known 2.3 s behind the sound that has been sent (3.6 s at most), and it ends with
the error of the second pass. Int8 rounding is not the same on every processor: IS1009a gives 26.1 on x64.

Going over the start again brings the share of speech given to the wrong person, live, from 6.7 to 4.9 % after a minute and
three quarters and from 4.5 to 2.8 % after two minutes and forty seconds (mean of eight of these conversations).

### What it was chosen against

The other way that needs no graphics card is to cut the sound with a small network (pyannote segmentation 3.0, MIT), take a
print of each piece (the same CAM++) and group them at the end. Seven of the conversations above (Spanish clean, one by
telephone, everything; English rooms and noise, everything; AMI ES2004a and EN2002a), mean error:

| | Error | With 0.25 s | Mixed up | While people talk |
|---|---|---|---|---|
| This engine | **16.5** | **5.2** | **0.8** | yes |
| Pieces and groups, threshold 0.9 (its best of 0.5, 0.8 and 0.9) | 22.0 | 12.5 | 8.8 | no |
| Pieces and groups, told how many people there are | 19.1 | 9.4 | 5.9 | no |

The other way is better in the clean one with two people (14.1 against 23.3) and, told how many there are, in the Spanish
one with everything (14.9 against 16.0). On the same x64 processor with two threads it takes 320 to 470 s for an hour of
sound; the second pass here, 80 to 110 s.

Prints, with 68 people, half in each language, heard clean, compressed, by telephone, in a room and in noise (equal error
rate between different conditions, other people of the same language only):

| Print | 2 s | 6 s | One of the two by telephone, 6 s | Processor time for a second of sound |
|---|---|---|---|---|
| CAM++ zh-en, 28 MB (chosen) | 5.1 % | 2.0 % | 1.8 % | 12 ms |
| ERes2Net, English | 4.8 % | 1.6 % | 1.3 % | 34 ms |
| ResNet34-LM | 5.1 % | 2.5 % | 1.8 % | 28 ms |
| TitaNet small | 8.7 % | 3.6 % | 2.4 % | 12 ms |

### Knowing people again

The 16 people of these four AMI groups, each named in one meeting (40 s of voice) and heard in the other three:

| Voice heard | Same microphones: name written | asked | nothing | Through a telephone: name written | asked | nothing |
|---|---|---|---|---|---|---|
| 5 s | 92 % | 7 % | 1 % | 8 % | 69 % | 24 % |
| 10 s | 99 % | 1 % | 0 % | 11 % | 81 % | 8 % |
| 20 s | 100 % | 0 % | 0 % | 15 % | 83 % | 1 % |

No written name was wrong, and nobody who was missing from the list was given one. Two different people were never more
alike than 0.63; the same person, 0.71 to 0.91 with the same microphones and 0.43 to 0.70 through a telephone. AMI records
each group on one day and in one room, so real life is harder: that is why the confidence never goes above 98 %.

In the page, **Tell voices apart** does it for a kept transcript with its recording (`transcript_voices`): phrases get their
voice and are cut where people change, as one change that can be undone, and a likely name is asked. **Known voices** lists
the people that are remembered, to rename or forget them.

The wire contract is in the module `boltagon_hoard/speakers/api.py`; tools: `speakers_separate`, `speakers_get`,
`speakers_name`, `speakers_people` and `speakers_forget`.
