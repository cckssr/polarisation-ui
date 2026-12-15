# CLAUDE.md

Guidance for Claude Code when working in this repository. Read this first every session.

## Project Overview

PySide6 desktop app for a **polarisation / Malus-law goniometer bench** built around an Arduino Nano ESP32 firmware.

Hardware surface (fixed — no sensors beyond these are planned):

| Role                 | Device                                                           | Transport                                 |
| -------------------- | ---------------------------------------------------------------- | ----------------------------------------- |
| Sample angle         | AS5048A #A (14-bit magnetic encoder)                             | SPI → Arduino                             |
| Detector-arm angle   | AS5048A #B                                                       | SPI → Arduino                             |
| Intensity (PD-TIA)   | ADS1220 24-bit ADC                                               | SPI → Arduino                             |
| PD-TIA discrete gain | 4 GPIO lines, high/low combinations                              | Arduino GPIO                              |
| Polariser rotation   | Thorlabs KDC101 + PRM1-Z8                                        | USB (pylablib)                            |
| ND-filter wheel      | Axial variable ND + stepper, ESP32 + DRV8825 (`src_nd_stepper/`) | USB serial (SCPI-style)                   |
| Spectrometer         | Avantes spectrometer + collection lens (spectral ellipsometry)   | USB or Ethernet (`avantes_usb`, optional) |

`calibration_tool/` is a sibling PySide6 app using a KDC101 reference stage to calibrate AS5048A eccentricity/ellipticity errors.

## Architecture blueprint

The SCPI redesign and the Designer-based UI overhaul are complete; there is no open phase plan. `ARCHITECTURE.md` is a project-agnostic architectural blueprint (deliberately reusable elsewhere) and does not track project status.

## Architecture

Strict 3-layer separation — violations are architecture failures.

```
ui/  →  infrastructure/  →  core/
ui/  →  core/                 (direct when needed)
```

**Forbidden**: `core/ → ui/`, `core/ → infrastructure/`, `infrastructure/ → ui/`.

### UI rules (oct-ui style) — MANDATORY

The UI follows the cross-project skill **`pyside-designer-ui`** (`~/.claude/skills/pyside-designer-ui/SKILL.md`); load it before any UI work. Project specifics:

- **Designer only.** Every widget, layout, dock, toolbar action and tab page is declared in a `.ui` file under `polarisation_ui/pyqt/`; Python only loads the form, applies strings, wires signals and updates state. Allowed in Python: base classes, `QFileDialog`/`QMessageBox`, event types, `QTimer`, `QSettings`, `QButtonGroup` (buttons in the `.ui`), graphics effects (the guide frame), adding items into Designer-declared containers (tabs, table rows, combo items, plot curves, the floating `GuideHint` form over the main window). There are **no exceptions** any more — the former ones (power calibration window, encoder debug dialog) are Designer forms now. pyqtgraph plot wrappers (`widgets/*_plot.py`) build only pyqtgraph content.
- **Object names** use the oct prefixes (`button`, `label` (caption), `value` (live value), `spin`, `combo`, `check`, `radio`, `edit`, `group`, `table`, `scroll`, `dock`, `action`, `led`, `lcd`, `tab`, `*Plot`).
- **Strings.** All user-visible German strings live in `polarisation_ui/config.json`: `ui.<form>.<objectName>[@tooltip|suffix|prefix|placeholder|title|tab]` (applied by `ui/i18n.py::apply_strings`), code-read texts as `ui.<form>.<snake_key>` via `config.text(...)`, status/warning/error texts as `messages.<area>.<key>` via `config.message(...)`, worker log/failure texts of `infrastructure/qt_threads.py` as `messages.workers.<key>` via `_msg(...)`, tab titles as `ui.tabs.<tab_id>`, plot labels as `ui.plots.*`. No German literal in Python (tests check this per module); code, logs and tests stay English.
- **Workflow for a form change:** edit the `.ui` → add strings to `config.json` → `polarisation_ui/pyqt/pyuic.sh <form>` (syncs the config texts into the `.ui`, regenerates `ui_<form>.py`) → wire signals. `.venv/bin/python -m polarisation_ui.pyqt.preview <form> --watch` shows a form without logic; it imports nothing from `infrastructure/` (promoted panels are built from their own form, pyqtgraph plots become placeholders) and must stay that way (`tests/ui/test_designer_forms.py`). Qt Creator opens `pyproject.toml` as a Python project (`[tool.pyside6-project]`, every `.ui` must be listed there); its Run starts the preview, which asks for a form and reloads on save. `tests/ui/test_designer_forms.py` fails when a form and the config drift apart.
- **Config access:** `infrastructure/config.py` — `load_config(path=None, overrides=None, profile=None) -> AppConfig`, `default_config()` (cached); widgets and dialogs take `config: AppConfig | None = None`. `import_config()` is a deprecated shim.
- **Plots** take background/foreground from the window palette (`ui/plot_style.py::style_plot`) and series colours from `plot_colors`; never hard-code `setBackground("w")`.
- **Profiles** (`profiles` in `config.json`): `expert` (full UI) and `student` ("Praktikum", the shipped default; hides the encoder debug window, every entry to the calibration windows and the `spectral_ellipsometry` tab). `profiles.<p>.hidden_widgets` names Designer objects per root (`main_window`, panel names, tab ids); `profiles.<p>.closed_docks` names main-window docks that start closed but stay available (the student event log); typos are reported by `ui/profile.py::apply_profile` and the tests. Code never checks the profile name.
- **Student guide** (`ui/guide.py`, toolbar action `actionGuide`): `core/guide.py` decides the step from a `GuideState` and the active experiment's `ExperimentPlan` (`guide.experiments.<tab_id>`: `setup` steps of detector/dark/zero, device `issues`, `needs_power` makes the detector step mandatory); `controllers/guide_controller.py` (`ctx.guide`) collects the state and tracks zero and skips **per experiment**, because the app is not restarted between experiments (the dark tare covers every gain stage and holds for the session). Steps: connect, group, experiment (tab bar click or _Weiter mit …_), the plan's setup steps, start, record, finish, save, done. Problems (`ISSUE_*`: reconnecting, link lost, unsaved points elsewhere, saturation, encoder fault, KDC101 missing, power calibration missing) are reported with the step. `StudentGuide` fills the `GuidePanel` form at the top of the right dock (step, hint, problems, `Danach: …`, foldable checklist + experiment overview behind _Ablauf_, `guide.overview_expanded`), frames the step's and problems' controls (`GuideFrameEffect`, active-group highlight colour, no layout change; frames follow one event-loop turn after the step change; a `QTabWidget` target stands for its tab bar) and on _Zeigen_ reveals the first one and opens the `GuideHint` note (`widgets/guide_hint.py`: opaque, beside the control's dock or side column towards the window centre, `guide.hint_width_px` wide, closes at the next click or Escape). Controls: `guide.targets.<step>`, `guide.tab_targets.<tab_id>`, `guide.issue_targets.<issue>` as `"<root>.<objectName>"` (roots of `profile_roots`; `tests/ui/test_guide.py` checks they exist). Texts in `ui.guide_panel`: `step_<step>[_<tab_id>]`, `hint_…`, `short_<step>`, `issue_<issue>[_<tab_id>]` (`{experiment}` = tab title); `test_every_combination_of_experiment_step_and_problem_has_its_own_text` requires the tab-specific record/finish/zero/required-step texts and an issue text for every issue a plan lists. On via `guide.enabled` (student override). A new experiment tab adds `guide.experiments.<tab_id>`, `guide.tab_targets.<tab_id>`, `step_/hint_record_<tab_id>`, `step_/hint_finish_<tab_id>` and `issue_<issue>_<tab_id>` per listed issue (`device_<module>` for a new required module).
- **Screens:** the main window must fit 1920×1080 with both docks and 1366×768 with the right dock collapsed (`tests/ui/test_small_screens.py`).
- `log_window.py` keeps its cross-thread logging bridge (`QObject`, `Signal`, `QTextCursor` imports).

### `polarisation_ui/core/`

Pure Python — **no PySide6, no Qt, no hardware I/O, no serial imports**.

- `models.py` — dataclasses: `AcquisitionSettings`, `DualEncoderReading`, `Frame`, `BrewsterPoint`, `MalusPoint`, `TabExport` (`sidecars`: extra CSVs written as `<stem>_<name>.csv`, e.g. raw spectra).
- `exceptions.py` — `GoniometerError`, `IncompatibleFirmwareError`, `ActuatorError` (`KDC101Error`, `KDC101TimeoutError`, `NDStageError`, `NDStageTimeoutError`), `JournalExportError`, `PM400Error`, `SpectrometerError(key, **fmt)` (key → `messages.spectrometer.<key>`).
- `utils.py` — `circular_mean_deg`, `linear_angle_grid`, `windowed_average_intensity`.
- `auto_calibration_settings.py`, `power_calibration.py` — auto-calibration settings and power-calibration logic.
- `guide.py` — student guide: step order per experiment (`ExperimentPlan`, `GuideState`, `current_step`), problems, checklist, experiment overview.
- `dark_tare.py` — dark-current tare over every PD-TIA gain stage (`DarkTareSettings` from `pdtia.dark_tare`, `DarkTareRun`: switch, settle, average); `DataController` keeps one offset per gain and subtracts the active one.
- `nd_filter.py`, `nd_linearity.py` — ND-wheel usable-range analysis and OD-vs-angle linearity / repeatability analysis over several scans.
- `ellipsometry.py` — rotating-analyser ellipsometry physics: RAE harmonic fit → (Ψ, Δ), two-phase pseudo-(n, k) inversion, three-phase ambient/film/substrate model fit (numpy grid search, no scipy dependency).
- `spectrometer.py` — `Spectrum`, `DarkSpectrum` (valid for its integration time/averages and `max_age_s`), `DarkPolicy` (light output that switches the LED off for automatic darks), `dark_problem`, auto-integration step (`next_integration_ms`, `is_converged`).
- `spectro_ellipsometry.py` — `SpectralSample`/`SpectralScan`, per-pixel RAE fit → Ψ(λ)/Δ(λ), pseudo n/k, `fit_cauchy_film` (thickness + Cauchy A/B over several AOIs), n/k tables (`parse_nk_table`, `interpolate_nk`).

### `polarisation_ui/infrastructure/`

Device adapters, serial I/O, Qt threading helpers, config, logging. No business logic, no UI imports. Qt is **allowed here only inside `qt_threads.py`** — nowhere else in infrastructure.

- `device_manager.py` — `GoniometerDeviceManager` (connect, reconnect, read_angles, diagnostics).
- `devices/dual_encoder.py` — `DualEncoderArduino` SCPI client.
- `devices/kdc101_polariser.py` — KDC101 polariser stage adapter.
- `devices/nd_stepper.py` — `NDStepperStage` client for the ND-filter wheel controller (angles in degrees, negative angles allowed — zero is only a reference; protocol documented in `src_nd_stepper/src/main.cpp`).
- `devices/intensity_actuator.py` — `PolariserActuator` / `NDFilterActuator` used by the power-calibration sweeps; device failures derive from `ActuatorError`.
- `devices/pm400.py` — PM400 power-meter adapter.
- `devices/spectrometer_base.py` (`SpectrometerBase` protocol), `devices/avantes_spectrometer.py` (`AvantesSpectrometer`: lazy import of the `avantes_usb` driver, bundled as the top-level package `avantes_usb/` (copy of `../spectrum-ui/avantes-driver/src/avantes_usb`, shipped in the wheel, `pyusb` is a core dependency), USB or Ethernet; driver errors → `SpectrometerError`).
- `spectro_engine.py` — `SpectroEngine` (no Qt): acquire, dark with the light switched off, auto integration, brightest analyser angle, analyser scan with automatic dark refresh. `material_files.py` loads n/k files.
- `mocks/mock_arduino.py` — PTY-based SCPI-speaking simulator for tests.
- `mocks/mock_kdc101_polariser.py`, `mocks/mock_pm400.py`, `mocks/mock_nd_stage.py` — in-memory device mocks.
- `mocks/mock_nd_stepper_firmware.py` — PTY-based simulator of the ND-stepper firmware, for `NDStepperStage` protocol tests.
- `mocks/mock_spectrometer.py` — `MockSpectrometer`: RAE spectra of a Cauchy film on a substrate, coupled to the analyser angle (the mock KDC101 in `SimulatedBench`).
- `mocks/mock_port_registry.py` — PTY port registry for mock discovery.
- `serial_device.py` — low-level serial/text/PTY I/O with auto-reconnect helpers.
- `qt_threads.py` — `QThread`-based workers (the only Qt usage in this layer).
- `logging.py`, `config.py`, `save_service.py`, `utils.py`.
- `session_journal.py` — append-only autosave (`~/.polarisation-ui/sessions/<ts>/journal.csv`).
- `modules/` — `HostModule` protocol + `ModuleRegistry` singleton; `kdc101_adapter.py` (adapter wrapping `KDC101Polariser`), `pm400_adapter.py`, `pm400.py` (PyMeasure PM400 instrument).

### `polarisation_ui/ui/`

PySide6 widgets and controllers. Thin event handlers — logic lives in controllers, core and infrastructure.

- `windows/main_window.py` — `MainWindow(config, simulate, persist)`: toolbar, left dock `dockControls` (Arduino, sample/detector stage, KDC101, detector panels), right dock `dockMeasurement` (guide, readouts + gain, measurement, save panels), central experiment tabs, bottom `dockEventLog`; layout persisted per profile in `QSettings`. `windows/auxiliary_windows.py` opens the dialogs below.
- `launcher.py` — `Launcher` builds the window for a profile and rebuilds it on a profile switch (reconnects devices). `profile.py` — `apply_profile`, `profile_roots`.
- `context.py` — `AppContext` (config + all controllers), `create(config, simulate, persist)`; `simulate=True` runs on `infrastructure/simulation.py::SimulatedBench` (mocks, incl. the spectrometer), also via `main.py --simulate`.
- `controllers/` — `connection_controller.py` (Arduino), `kdc_controller.py`, `pm400_controller.py`, `detector_controller.py` (PD-TIA gain + auto-switch, PD-TIA id synced with the Arduino's flash, calibration profile, dark tare over all gain stages), `measurement_controller.py` (start/stop/reset, file name, save), `session_controller.py` (session state, orphan journals), `status.py` (`StatusHub`), `guide_controller.py` (student-guide state → `step_changed`), `spectrometer_controller.py` (`ctx.spectrometer`: device list/connect, live view, settings, darks, auto integration, analyser scan in `qt_threads.py` workers; registers the `spectrometer` host module), `data_controller.py` (`DataController`, 10 Hz poll, Qt signals `frame_ready`, `angles_updated`, `intensity_updated`, `power_updated`, `error_occurred`, `retry_connecting`, `reconnect_succeeded`, `connection_lost`, …). Controllers never touch widgets.
- `widgets/panels/` — one Designer form + thin `QGroupBox` class per dock panel (signals + setters, no device access).
- `widgets/tab_host.py` — tab creation, module gating, `hidden_tabs`, required stream sources, event fan-out. `widgets/plot_tab_base.py`, `widgets/tab_registry.py`, `widgets/tab_title.py` (`TabTitle` descriptor → `ui.tabs.<tab_id>`).
- `widgets/tabs/` — `brewster_tab.py`, `malus_tab.py`, `waveplate_tab.py` (requires `kdc101`), `ellipsometry_tab.py` (physics in `core/ellipsometry.py`), `power_drift_tab.py`, `spectral_ellipsometry_tab.py` (requires `spectrometer`, KDC101 for the scan; expert only).
- `widgets/*_plot.py` — pyqtgraph plots (labels from `ui.plots`); `widgets/event_log_panel.py`, `elided_label.py`, `vscroll.py` (`lock_vertical_scroll`).
- `windows/encoder_debug_window.py` (SCPI terminal, diagnostics), `power_calibration_window.py`, `auto_power_calibration_window.py`, `log_window.py`; `dialogs/acq_settings.py`; `common/` (status LED, status bar, dialogs, PM400 combo, busy check, session prompts).
- `i18n.py` (`apply_strings`), `plot_style.py` (`style_plot`, `plot_colors`).
- `guide.py` (`StudentGuide`, `GuideFrameEffect`) + `widgets/panels/guide_panel.py`, `widgets/guide_hint.py` — the student guide (right-dock panel, hint note).
- Qt Designer files live under `polarisation_ui/pyqt/` (`*.ui` sources, `ui_*.py` generated by `pyuic.sh`, plus `forms.py`, `sync_texts.py` and `preview.py`).

### Data flow

```
Arduino (SCPI 2.0.x over serial)
  → DualEncoderArduino (parses responses)
  → GoniometerDeviceManager (lifecycle, reconnect)
  → DataController (QTimer 10 Hz, circular averaging)
  → Qt signals
  → controllers (connection, detector, measurement, …) / TabHost
  → MainWindow panels / plot widgets / PlotTabBase subclasses
```

## Build & Run

**The project uses a `.venv` at the repo root.** Either activate it (`source .venv/bin/activate`) or invoke the interpreter explicitly (`.venv/bin/python`, `.venv/bin/pytest`, …). Do not call the system `python` or `pytest`.

```bash
# Install (dev extras include ruff, pytest-cov)
.venv/bin/pip install -e ".[dev]"

# Run the app (--simulate: mock devices, --profile expert|student)
.venv/bin/python main.py
.venv/bin/python main.py --simulate --profile student

# Regenerate Designer modules (all forms or the named ones) / preview a form
polarisation_ui/pyqt/pyuic.sh [form ...]
.venv/bin/python -m polarisation_ui.pyqt.preview main_window --watch   # no args: pick a form

# Run all tests (Qt tests headless)
QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/

# Single test file
.venv/bin/pytest tests/infrastructure/test_dual_encoder_with_mock.py

# Calibration-tool tests (shared venv)
cd calibration_tool && ../.venv/bin/pytest tests/
```

Firmware (code lives in `./src_arduino/`; PlatformIO is globally available):

```bash
cd src_arduino
pio run                    # build
pio run -t upload          # flash
pio device monitor         # serial monitor (for manual SCPI)
```

## SCPI Reference

The Arduino firmware (v2.2.0) speaks SCPI-style commands over USB serial. **Source of truth: `src_arduino/src/scpi.cpp`** — do not duplicate the full tree here; full documentation is in `docs/scpi-reference.md`. Clients must check `SYST:VERS?` on connect and reject firmware `< 2.0.0` with `IncompatibleFirmwareError`.

Top-level subsystems (as implemented in firmware 2.2.0):

| Subsystem                                                                      | Purpose                            | Example                 |
| ------------------------------------------------------------------------------ | ---------------------------------- | ----------------------- |
| `*IDN?`, `*RST`, `*CLS`, `*TST?`, `*OPC`, `*OPC?`, `*WAI`                      | IEEE 488.2 common                  | `*IDN?`                 |
| `MEAS:ENC:ANGL?`, `MEAS:ENC:MAGN?`                                             | One-shot encoder reads             | `MEAS:ENC:ANGL? BOTH`   |
| `MEAS:ADC:VOLT?`, `MEAS:ADC:TEMP?`, `MEAS:ALL?`                                | One-shot ADC reads                 | `MEAS:ADC:VOLT?`        |
| `CONF:ENC:ZERO`, `CONF:ENC:ERR`                                                | Encoder config (zero, error-clear) | `CONF:ENC:ZERO A`       |
| `CONF:ADC:MUX/GAIN/RATE/MODE/FIR/VREF/TEMP/PWR`                                | ADS1220 config                     | `CONF:ADC:VREF EXT`     |
| `CONF:PDTIA:GAIN`                                                              | PD-TIA discrete gain stage         | `CONF:PDTIA:GAIN 2`     |
| `CONF:PDTIA:ID`                                                                | PD-TIA device id in NVS flash      | `CONF:PDTIA:ID E20057`  |
| `CONF:SRC`, `CONF:RATE`                                                        | Streaming sources and rate         | `CONF:SRC ENC:BOTH,ADC` |
| `INIT:CONT ON/OFF`, `INIT`, `ABOR`                                             | Stream control                     | `INIT:CONT ON`          |
| `FETC:ENC:ANGL?`, `FETC:ADC:VOLT?`, `FETC:ALL?`                                | Fetch last frame (aliases MEAS:*)  | `FETC:ALL?`             |
| `READ?`, `READ? ADC`, `READ? ADC:T`                                            | Arm and fetch                      | `READ?`                 |
| `SENS:ADC:*?`, `SENS:PDTIA:GAIN?`, `SENS:PDTIA:ID?`, `SENS:SRC?`, `SENS:RATE?` | Query current config               | `SENS:ADC:VREF?`        |
| `SYST:ERR?`, `SYST:VERS?`, `SYST:UPTIME?`, `SYST:HELP?`, `SYST:DEB`            | System/error/version               | `SYST:ERR?`             |
| `DIAG:ENC?`, `DIAG:ADC?`, `DIAG:PDTIA?`, `DIAG:SELF?`                          | Diagnostics                        | `DIAG:ADC?`             |

Streaming frame format: `DATA:FRAME seq=<n>,tsMs=<ms>,angA=<deg>,angB=<deg>,adcV=<V>,adcT=<C>,pdGain=<n>,stat=<flags>` (only sources enabled by `CONF:SRC` are included; `seq`, `tsMs`, and `stat` are always present).

## Plot-Tab Extensibility

Experiment tabs will each own their controls + plots and subscribe to the data streams they need.

```python
# polarisation_ui/ui/widgets/tabs/my_experiment.py
class MyExperimentTab(PlotTabBase):
    tab_id = "my_experiment"
    tab_title = TabTitle()               # German title from config.json ui.tabs.my_experiment
    required_sources = {"ENC:BOTH", "ADC"}
    required_modules: set[str] = set()   # e.g. {"kdc101"} when KDC is required

    def build(self) -> None:
        # load Ui_MyExperimentTab from my_experiment_tab.ui, apply_strings, wire signals
        ...

    def on_frame(self, frame: Frame) -> None:
        # per-sample update
        ...
```

Register once in `widgets/tabs/__init__.py`:

```python
TabRegistry.register(MyExperimentTab)
```

`TabHost` instantiates registered tabs, hides those whose `required_modules` are not injected or that the active profile lists in `hidden_tabs`; `MainWindow` never names a concrete tab. Tabs with points implement `get_saved_points()` / `build_export()` (Save, guide progress); `persist_points = False` keeps a long recording (power drift) out of the session state. A tab that starts threads overrides `shutdown()`: `MainWindow.closeEvent` calls `TabHost.shutdown()` before the devices are released (KDC sweeps use `plot_tab_base.stop_kdc_sweep`). Add the tab's form strings under `ui.my_experiment_tab` and its title under `ui.tabs.my_experiment`, and its guide entries (`guide.experiments.my_experiment`, `guide.tab_targets.my_experiment`, `ui.guide_panel.step_record_my_experiment` / `hint_record_…` / `step_finish_…` / `hint_finish_…` and `issue_<issue>_my_experiment` per listed issue).

## Connection Resilience Policy

- On read failure, poll pauses and `error_occurred` is emitted.
- Reconnect attempts use exponential backoff: 1 s → 2 s → 4 s → 8 s, cap 15 s.
- Reconnect state is surfaced via the status bar; controls are **not** disabled during `RECONNECTING`.
- **Measurement session and buffers survive reconnect** — a gap marker is written to the journal.
- All `CONF:*` state (ADC gain, mux, PD-TIA stage, stream sources/rate) is reapplied automatically on reconnect from a `DesiredState` snapshot.
- The encoder zero (`CONF:ENC:ZERO`) lives in firmware RAM and cannot be reapplied. A reconnect compares the firmware boot time (`SYST:UPTIME?`) with the previous link; on a restart `DataController.encoder_zero_lost` fires, the host detector offset is reset, the status bar warns and the guide asks for the zero again.
- Every `frame_ready` is flushed to an append-only session journal (`~/.polarisation-ui/sessions/<ts>/journal.csv`) with `fsync` every ~1 s, so recorded data is durable across crashes or unrecoverable disconnects. Explicit Save exports the journal to the user's chosen file.
- `connection_lost` (backoff cap exhausted) is terminal → modal dialog with "Export partial data" pointing at the journal.
- Orphan journals are detected on startup and surfaced for recovery export.

## Git Workflow

Branch naming: `feat/…`, `fix/…`, `refactor/…`, `docs/…`. Base branch: `main`.

Commits:

- **One commit per phase.** A phase is one self-contained step of a plan (or one logical change when there is no plan). Commit it as soon as it is done, without asking again, so phases never pile up uncommitted. Do not split a phase by file or sub-step, and do not run work across a phase boundary in parallel.
- **Before every commit:** `.venv/bin/ruff format polarisation_ui tests`, `.venv/bin/ruff check polarisation_ui tests`, `prettier --write` on changed Markdown/JSON (never on generated `ui_*.py`), and `QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/` must pass.
- **Conventional Commits:** `type(scope): imperative subject`, e.g. `fix(calibration): apply profiles to the raw voltage` or `feat(malus): add cos² fit overlay`. Types: `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `build`, `ci`, `chore`, `style`. The scope is the area (`calibration`, `scpi`, `ui`, `nd`, `pm400`, `build`, …) and may be left out. Mark breaking changes with `!` (`feat(scpi)!: …`) and a `BREAKING CHANGE:` footer. The body explains the why.
- Merging another branch in is its own phase; type the merge commit by its content (e.g. `fix(calibration): merge calibration_improvment …`).
- Never `push --force` to `main`.
- Never amend unless the user explicitly asks.
- Never skip hooks (`--no-verify`) unless the user explicitly asks.

PRs via `gh pr create`. Use `/review` for code review and `/security-review` for a security pass before opening a PR. Keep the title short; put details in the body.

## Claude Pro — Rate-Limit & Session Directives

Keep main context lean so Pro-plan rate limits go further:

- **Prefer `Grep` / `Glob`** over spawning an `Agent` for targeted lookups. Spawn subagents only for genuinely parallel exploration or multi-file refactors.
- **Never re-read a file you just edited** — the harness tracks state; re-reading only burns cache.
- **Do not generate report / summary `.md` files** unless the user explicitly asks. Work from conversation context.
- Use absolute paths; use `TodoWrite` for multi-step tasks; keep inter-tool narration short.
- **Remind the user to `/clear` or start a new conversation** at the end of a completed task or when the conversation grows long — this drops cache tokens and keeps the next session fast and cheap. Natural boundaries: end of each phase of a plan, after a commit, after a long debugging session.
- After any phase that changes public APIs or the SCPI tree, update `README.md`, `docs/scpi-reference.md` and this file in the same phase.

## Testing Conventions

- `pytest` at repo root for `tests/`; `calibration_tool/tests/` has its own suite (same venv).
- **Mock hardware via `MockArduino`** (PTY-based SCPI simulator at `polarisation_ui/infrastructure/mocks/mock_arduino.py`) — do not invent new mock transports.
- **Every resilience change gets a disconnection-path test.** Use `MockArduino.kill_pty()` to tear down the PTY mid-stream and simulate a sudden disconnect.
- Type hints required on new code; no unqualified `Any`.
- UI tests use the `window` / `connected` fixtures of `tests/ui/conftest.py` (`MainWindow(config, simulate=True, persist=False)`, QSettings redirected) — hardware is never required. Controller tests live in `tests/ui/controllers/`, panel tests in `tests/ui/panels/`.
- Required UI guards: `test_designer_forms.py` (forms ↔ config), string-key resolution per form, `test_small_screens.py`, `test_profile.py`.

## Troubleshooting

- **Serial port busy** on connect → close `pio device monitor`, Arduino IDE, or other serial clients; replug USB if the TTY is orphaned.
- **ADS1220 no response** → check CS/DRDY pins in `src_arduino/src/config.h`; `DIAG:ADC?` dumps registers when reachable.
- **Firmware version mismatch** → client queries `*IDN?` on connect and refuses incompatible firmware (< 2.0.0) with `IncompatibleFirmwareError`.
- **PTY mock tests hang on macOS** → confirm `select.select()` path in `MockArduino`; check `mock_arduino.py` daemon thread lifecycle.

## New Feature Workflow

1. Define / extend domain dataclass in `core/models.py`.
2. Add adapter method in `infrastructure/devices/*` (and its mock counterpart in `mocks/mock_arduino.py`).
3. Surface via `DataController` signals or a dedicated controller method.
4. Consume from the owning `PlotTabBase` subclass or existing widget.
5. Add tests alongside: core → pure unit; infrastructure → against `MockArduino`; ui → with `QTest`.
6. Update `README.md`, `docs/scpi-reference.md` and this file if the change touches public APIs or SCPI.

## Naming Conventions

| Item                 | Convention                                      |
| -------------------- | ----------------------------------------------- |
| Abstract interfaces  | `{Name}Adapter` or `{Name}Base`                 |
| Mock implementations | `{Name}Mock` or `Mock{Name}`                    |
| Real implementations | `{Name}{Transport}` (e.g. `DualEncoderArduino`) |
| Type hints           | Required; no unqualified `Any`                  |

## Calibration Tool

`calibration_tool/` is a standalone sibling PySide6 app correcting AS5048A misalignment against a Thorlabs KDC101 reference stage. Its own `main.py`, `config.py`, `devices/`, `calibration/`, `plotting/`, `tests/`.

It currently **duplicates** the encoder-client concept (`calibration_tool/devices/arduino_encoder.py` vs. `polarisation_ui/infrastructure/devices/dual_encoder.py`). Consolidation onto the main-app's infrastructure is a deferred follow-up — don't pick it up incidentally. The host-side KDC101 driver is now implemented at `polarisation_ui/infrastructure/devices/kdc101_polariser.py` (using pylablib); `calibration_tool/devices/kdc101_stage.py` is the calibration tool's independent copy.

## ND-Stepper Firmware

Separate PlatformIO project under `./src_nd_stepper/` (generic ESP32 + DRV8825) that turns the axial ND-filter wheel. Build/flash from that directory (`pio run`, `pio run -t upload`). Pin map, microstepping, gear ratio and the optional home switch live in `src/config.h`; it reuses the SCPI line parser from `src_arduino/src/scpi_parse.inc`. This is a different device from the encoder/ADC Arduino below.

## Arduino Firmware

PlatformIO project under `./src_arduino/` (Arduino Nano ESP32). All builds and tests execute from within `src_arduino/`. PlatformIO (`pio`) is globally available via `.zshrc`.

Key files:

- `src/main.cpp` — setup/loop dispatcher.
- `src/scpi.cpp` / `scpi.h` — SCPI parser and command dispatcher (source of truth for the protocol).
- `src/encoder.cpp` / `encoder.h` — AS5048A handlers.
- `src/state.cpp` / `state.h` — `ErrorQueue`, `AcqStats`, `StreamConfig`, `AppState`.
- `src/settings_store.cpp` / `settings_store.h` — settings kept in NVS flash (the PD-TIA id); `src/pdtia_id.inc` validates the id (shared with the native test like `scpi_parse.inc`).
- `src/config.h` — pins, firmware identity, baud rate, `FW_VERSION`.
- `lib/AS5048A/` — SPI encoder driver.
- `lib/ADS1220/` — ADS1220 driver (wired into SCPI; all `CONF:ADC:*` / `MEAS:ADC:*` / `DIAG:ADC?` commands are implemented).
