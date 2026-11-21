# RFC board

## Proposal: single 3D live / preview monitor

**Status:** implemented in the web app; Safari testing and a later club
comparison are pending. The limited 3D monitor is in scope in
[project.md](project.md#7-user-interface). No desktop build has been made.

### Goal and interaction

- Replace the two side-by-side room monitors with one simple 3D view of the room.
  It shows **LIVE** normally and switches immediately to **PREVIEW** when Preview
  starts. GO returns the view to **LIVE**. No separate selector is needed: the
  real room shows live output while the monitor shows the staged preview. This
  display must not itself start Preview, press GO, change lighting state or send DMX.
- Show fixture colours and brightness, moving-head beams and surface hits, ring
  sections, strobe, haze and current effects in the selected context, using the
  existing rendered output. Keep fixture names, true output percentages, safety
  warnings, enlarged view and unplaced-fixture information legible.
- Show the entire room from outside, with an unobstructed view into it. Use a
  camera looking at the room centre, with 360° horizontal orbit, elevation,
  zoom and a reset button. Keep controls usable in the controller's narrow pane
  and enlarged view.
- Preserve fixture placement in an explicit **Edit positions** mode. The user
  prefers visual setup: place fixed fixtures and set their aim visually, with a
  clear way to adjust height and distinguish position from aim. An orthographic
  top-down placement aid can avoid ambiguous 3D dragging; it is an editing tool,
  not a second output monitor. Unplaced fixtures remain visible in the tray.

### What the current system can and cannot tell us

- `/api/map` supplies separate live/preview colours, brightness, strobe, ring
  sections, haze and 3D moving-head hits and origins. It is polled every 400 ms.
  Hits use the existing calibrated beam / room intersection logic, not a second,
  frontend-only aiming or safety calculation.
- The stored map positions are x/y display positions; calibrated moving-head
  mounting positions are separate 3D data. Agree how they relate before
  drawing a beam: use the calibrated origin when available, and do not silently
  treat an independently placed map dot as a calibrated mounting point.
- Fixed lights and the hazer do not all have configured 3D mounting positions,
  directions, beam angles or target surfaces in the map data. Include a setup
  visual setup workflow in the first version for their positions and, for fixed
  lights, aim. Store position and aim in the existing room coordinate system; a
  hazer needs a location and an x/y emission direction. Existing x/y map positions
  can be starting points, but height and aim need user input. Until configured,
  show output indicators and mark spatial projections unavailable. Beam width
  must be verified or explicitly schematic; never guess fixture specifications.
- Output is commanded/estimated, not sensor feedback. Calibration error,
  movement lag, beam width, obstructions and reflections are not measured; a
  surface hit is not a safety guarantee. Never bypass beam guard, blackout,
  master or other output protections. Preserve the existing distinction that
  Preview ignores blackout for its rehearsal display, while LIVE reflects it.
- The 400 ms update interval limits how accurately fast FX and movement can be
  displayed. Strobe is represented schematically with the existing screen blink
  cap; ring orientation and haze remain illustrative, not physical simulation.
  Measure responsiveness before deciding whether a faster update mechanism is
  necessary; do not imply the monitor reproduces every DMX frame.

### Proposed implementation steps

1. Finalise the setup workflow and scope; amend [project.md](project.md) to
   explicitly allow this limited 3D monitor.
2. Extend the existing map response with room height and available calibrated
   3D head origins and live/preview surface hits. Add validated, persistent
   fixed-fixture geometry and setup controls, preserving existing positions,
   files and configurations. Retain the existing map placement API and old x/y
   fields unless a deliberate migration is agreed.
3. Build a single room view that follows the application's Preview state. Draw a simple room,
   fixtures and schematic beams/surface hits, reusing current output colours,
   rings, haze and strobe information. Keep existing edit and enlarge workflows.
   Choose the simplest rendering method that provides the agreed orbit and
   legibility; if a 3D dependency is needed, explain the trade-off before adding it.
4. Verify separately in simulation: automatic live/preview switching and GO, live exceptions,
   blackout/master, colours and effects, moving and blocked beams, rings, haze,
   missing calibration/positions, fixture editing, camera controls, resizing and
   reduced-motion behaviour. Add focused automated tests for geometry/data and
   selection; visually check both compact and enlarged views. No real DMX tests.
5. Update setup and usage documentation. A supervised club comparison can assess
   how well the estimated hits match the physical fixtures; it cannot certify safety.

### Still to decide

- **Agreed:** visual and XYZ input both update fixture position; fixed-light
  orientation is set graphically with display-only test beams. Editing a moving
  head's actual mounting position from the map requires an explicit safety
  confirmation and the existing positioning service; saving can immediately
  affect real output through the beam guard.
- **Agreed:** distinguish narrow moving-head/booth-spot beams from broad wash
  light; show wash as diffuse, fading light without a ground spot. Haze must
  travel in its configured room direction as the camera moves. Assess effect
  smoothness after the first implementation.
- **Visual setup design:** decide the exact interactions for selecting a fixture,
  placing it in x/y, adjusting height and pointing it at a surface. Visually
  entered geometry is an estimate, not physical calibration. Moving-head setup
  must continue using its existing calibrated geometry and safety controls.
  > I think the tool shall allow both workflows: free positioning of the fixture in the map and defining this as actual position in the xyz room. And the other way around: user inputs xyz and it is placed in the map. For orientation I think it's fine to let the user do this graphically with test beams turned on on the map.
- **Effect smoothness:** assess whether 400 ms polling is sufficient for the
  desired display, or whether the monitor needs faster updates. Neither option
  should interfere with the lighting output loop.
  > I suggest we define tests after first implementation to understand whether it's sufficient or not.

  > What I'm missing: there needs to be a clear distinction between beams (moving heads and DJ booth spots) and wash light as they both provide very different kind of light which should be reflected in the visualization. Again, doesn't need to be a super douper rendering, but good enough to see it - and overall it still should look appealing :-)

## Performance mode: open work

Looks, wait-for-NEXT sequences, accents, quantize, live modifiers and two-state zone permissions are implemented in simulation. Their club tests are still pending.
For the implemented behaviour and architecture, see [project.md](project.md).

## Pending club tests

Test with no audience, using the existing safety precautions and confirmed output
configuration. Do not send real DMX from automated tests.

- [ ] **Looks and fader pickup:** capture and recall looks with FX and group/single
  modes; check blocked-part feedback, unaffected strips and fader pickup.
- [ ] **Sequences and NEXT:** run looks with FX and modes; check timed and waiting
  steps, NEXT during a fade and on a paused or final step, and the status display.
- [ ] **Accents:** test held and beat-duration accents, including restoration of
  the underlying look and FX, and verify NEXT flashes on the beat.
- [ ] **Quantize:** check next-beat launches of looks, accents, sequences and NEXT,
  including queued feedback and the METRONOME indicator.
- [ ] **Live modifiers and zone permissions:** check FX and sequence speed, tint
  and exclusions, reset, and included/excluded zone behaviour.
- [ ] **End-to-end performance:** from "Deep Blue", run Build → wait → NEXT on the
  next beat → Drop (look, strobe and Move FX) → Peak waiting. Trigger a two-beat
  white accent and confirm Peak and its FX return intact, unrelated strips remain
  untouched, faders do not jump and DMX output stays smooth.
- [ ] Re-test features added since v1.0: Combo FX, Colour FX pad picker, the Move FX
  editor (three modes, map, zone quick-include) and APC pad picking of Move routes.

The broader club checklist and remaining hardware checks are in
[project.md](project.md#10-open-items-and-club-checklist). The step-by-step
[testing.rfc](testing.rfc) also contains earlier tests; its three-state zone
permission instructions predate the current two-state implementation.

## Backlog

- Investigate moving heads missing precise targets after startup at the club,
  alongside the club test. See the aim accuracy analysis in
  [project.md](project.md#later).
- OSC implementation and MIDI clock sync from another Mac via Ethernet.
- Shows / set lists and NEXT/BACK through cues remain deferred.
- Parameterised macros, OSC/Resolume, timelines and scripting were marked later or never; they are not part of the current performance-mode scope.
