# R&D Concepts, not tested, not for building

> **Read this first.** Everything on this page is an R&D concept: an idea
> written down with a rough parts list, or only in words. **Nobody has
> built any of them. None is tested. None is for building.** The published
> firmware does not drive their extra parts, so a build would also need new
> firmware that does not exist yet.
>
> - None of them is a medical device, a hearing aid, or safety or
>   protective equipment, and none makes a medical, health or safety claim.
> - Where a concept shows a robot's status, it only displays what the
>   robot's own gate reports. robot-gate is a software check with no PL or
>   SIL credit. It never replaces a hardwired emergency stop within reach.
> - The guide at https://hearaura.app/build-glasses/ does not offer these
>   under "Build this". It lists them only under "R&D Concepts", by name and
>   summary, with a link here. Their recipe files carry no parts: the rough
>   parts lists are kept here, in
>   [`rd-concepts/concept-parts.json`](rd-concepts/concept-parts.json).

If you want to build something, start with a recipe the guide offers. Those
are designed with lessons and checks, and the firmware is written for them
(it has still not run on a real board; see "What has and has not been
tested" in the [README](../README.md)).

## How a concept could become a build

A concept moves to the build path only after someone has built one of the
tested recipes, sent a build report, and then built and reported the
concept itself as a research build. At that point it gets
`"kind": "build"`, lessons, and a plain list of what was and was not
checked. Until then `scripts/check.py` refuses a concept that has lessons
or parts, and refuses a concept name that does not say "(R&D concept".

## Display concepts

Different screens on the same idea as the one-eye glasses. Design notes:
[`rd-concepts/DISPLAY-VARIANTS.md`](rd-concepts/DISPLAY-VARIANTS.md) and
[`rd-concepts/PINOUTS.md`](rd-concepts/PINOUTS.md).

| Concept | Recipe | What is untested |
|---|---|---|
| Single-color glasses, slim screen | [`single-color-xr-slim`](../recipes/single-color-xr-slim/recipe.json) | Everything. The 128x32 screen needs a different screen driver in the firmware |
| Single-color glasses, 1.12 inch screen | [`single-color-xr-studio`](../recipes/single-color-xr-studio/recipe.json) | Everything. The screen, vibration motor, touch pad and battery gauge need firmware that does not exist |
| Single-color glasses, four microphones | [`single-color-xr-pro`](../recipes/single-color-xr-pro/recipe.json) | Everything. Four-microphone direction sums are tested on simulated sound only |
| Color screen glasses | [`multi-color-xr-rgb`](../recipes/multi-color-xr-rgb/recipe.json) | Everything. The firmware has no driver for the color screen |

## Workplace and helmet concepts

Research sketches about showing a robot's status, as text, to a person
working near it. Design notes:
[`rd-concepts/WORKPLACE-HELMETS.md`](rd-concepts/WORKPLACE-HELMETS.md).

These are **not** protective equipment and **not** detectors or warning
systems. Never drill, heat or glue a hard hat, safety eyewear or a helmet.
The thermal visor sketch is for a classroom or lab only: never take it into
fire, smoke, hazardous air or an explosive atmosphere.

| Concept | Recipe |
|---|---|
| Hard-hat clip-on display | [`workplace-construction-hardhat`](../recipes/workplace-construction-hardhat/recipe.json) |
| Machine-shop clip-on display | [`workplace-cnc-machinery-cobot`](../recipes/workplace-cnc-machinery-cobot/recipe.json) |
| Thermal camera visor, classroom demo | [`workplace-firefighter-thermal-visor`](../recipes/workplace-firefighter-thermal-visor/recipe.json) |
| Warehouse visor with UWB ranging | [`workplace-warehouse-fleet-uwb`](../recipes/workplace-warehouse-fleet-uwb/recipe.json) |
| Field helmet with GPS and LoRa | [`workplace-field-ag-lora-gnss`](../recipes/workplace-field-ag-lora-gnss/recipe.json) |

## Skin-electrode concepts (text only)

These two ideas would place electrodes on the skin. The project publishes
**no wiring, no parts list and no build steps** for them, and the guide
does not show them at all. They are kept here as text so the idea is not
lost. Their recipe files have empty parts lists, and `scripts/check.py`
refuses a skin-electrode recipe that is anything other than a text-only
concept.

Anything that connects a person's skin to electronics raises questions this
project has not studied: electrical isolation from chargers and computers,
skin reactions, and the rules that apply to devices that measure the body.
None of these concepts has been reviewed by anyone qualified to answer
them. Do not build them from this page.

### Multimodal input glasses

Recipe: [`wheelchair-multimodal-concept`](../recipes/wheelchair-multimodal-concept/recipe.json)

The idea: a person who finds some inputs tiring could have several ways to
send the same short answer, and use whichever is easiest at the moment.
Candidate inputs written down so far: head motion from the motion sensor,
a blink seen by a small light sensor, a soft or hard puff into a tube, a
standard 3.5 mm switch, and signals picked up by skin electrodes near the
eyes or jaw. Each input would only ever propose an answer; any robot action
would still go through the robot's own gate and a person with a hardwired
emergency stop within reach.

Open questions: whether any of this is easier than an off-the-shelf switch;
how often each input fires by mistake; and everything in the paragraph
above about skin electrodes. This is not a medical device and not an
augmentative communication device.

### 16-channel biosignal module

Recipe: [`biosignal-16ch-concept`](../recipes/biosignal-16ch-concept/recipe.json)

The idea: a separate battery-powered board, on a custom circuit board, that
would record many channels of skin-electrode signals and send them over
Bluetooth for research. It would need fine-pitch parts that cannot be hand
soldered, a careful power design, and expert review before it touched
anyone. It is listed here as a research direction only. No parts list, no
schematic and no wiring are published.
