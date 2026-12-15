# Polarisation-UI

[![CI](https://github.com/cckssr/polarisation-ui/actions/workflows/ci.yml/badge.svg)](https://github.com/cckssr/polarisation-ui/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)

Desktop application for polarisation experiments on a manual goniometer bench. The application reads two absolute magnetic encoder angles (sample stage and detector arm) and an ADS1220 photodiode intensity simultaneously over SCPI from an Arduino Nano ESP32. Angle changes are manual by default; an optional Thorlabs KDC101 + PRM1-Z8 motorised stage drives the automated wave-plate sweep and power-calibration workflows. The focus is on stable live display, reproducible point capture, and clean export.

Experiments supported out of the box: Malus's Law, Brewster's angle, and wave plates (λ/4, λ/2). Additional experiments (optical rotation, Fresnel coefficients, ellipsometry) are planned as pluggable tab modules — see [Roadmap](#roadmap).

---

## Table of Contents

- [Hardware](#hardware)
- [Physics Background](#physics-background)
- [Installation](#installation)
- [Usage](#usage)
- [Configuration](#configuration)
- [Architecture](#architecture)
- [Development](#development)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Hardware

| Component            | Role                                                      | Interface         |
| -------------------- | --------------------------------------------------------- | ----------------- |
| Arduino Nano ESP32   | SCPI 2.2.0 host — runs firmware in `src_arduino/`         | USB serial        |
| AS5048A (encoder A)  | 14-bit magnetic rotary encoder — sample/polariser stage   | SPI → Arduino     |
| AS5048A (encoder B)  | 14-bit magnetic rotary encoder — detector/analyser arm    | SPI → Arduino     |
| ADS1220              | 24-bit delta-sigma ADC — photodiode transimpedance output | SPI → Arduino     |
| PD-TIA discrete gain | 4-bit GPIO-controlled transimpedance gain stage           | 4× GPIO → Arduino |
| Thorlabs KDC101      | Motorised rotation stage for automated angle scanning     | USB (pylablib)    |
| Avantes spectrometer | Detector with collection lens for spectral ellipsometry   | USB or Ethernet   |

The sample and detector stages are mechanically coupled: the detector arm moves at twice the angular velocity of the sample stage (`θ_detector = 2 × θ_sample`), as required by reflection geometry.

### Firmware

Firmware lives under `src_arduino/` and is built with PlatformIO:

```bash
cd src_arduino
pio run            # build
pio run -t upload  # flash to Arduino Nano ESP32
```

---

## Physics Background

### Malus's Law

When linearly polarised light passes through a second polariser (analyser) at angle θ relative to the first, the transmitted intensity follows:

```math
I(θ) = I₀ · cos²(θ)
```

The ADS1220 measures photodiode current proportional to I; Encoder A reads the polariser angle; Encoder B reads the analyser angle. A live cos² fit and peak readout are displayed on the Malus tab.

### Measurement Geometry

```ascii
Light source → Polariser (Encoder A) → Sample/medium → Analyser (Encoder B) → Photodetector (ADS1220)
```

Encoder B is mechanically linked so that a complete detector scan corresponds to a full polarisation state sweep.

### Ellipsometry

The bench doubles as a rotating-analyser ellipsometer (RAE): fixed polariser (azimuth `P`) → sample at angle of incidence `θ` → rotating analyser (KDC101, optionally rotated by hand) → photodetector. The analyser intensity is a two-harmonic function of its azimuth `A`:

```math
I(A) = I₀ · [1 + α·cos(2A) + β·sin(2A)]
```

fit exactly (linear least squares, no iterative solver) to recover `α, β`, then converted to the ellipsometric angles:

```math
tan(Ψ) = √((1+α)/(1-α)) · |tan(P)|,   cos(Δ) = β / √(1-α²)
```

A rotating-analyser ellipsometer only measures `cos(Δ)`, so the sign of `Δ` is fundamentally undetermined (a compensator would be needed to resolve it) — this is surfaced in the tab and in export metadata, not hidden. `(Ψ, Δ)` at one angle of incidence inverts in closed form to a pseudo refractive index `(n, k)` for a bare sample; a series across several angles of incidence (set by hand, since the sample/detector arm are not motorised) additionally fits a 3-phase ambient/film/substrate model for thickness and film index, reporting alternative thickness solutions where the single-wavelength measurement is periodically ambiguous. See `polarisation_ui/core/ellipsometry.py` for the full derivation and `EllipsometryTab` for the workflow.

**Spectroscopic ellipsometry** applies the same RAE fit to every spectrometer pixel at once: a broadband LED, the fixed polariser, the KDC101-driven analyser and an Avantes spectrometer give `(Ψ(λ), Δ(λ))` per angle of incidence, the pseudo `(n(λ), k(λ))` of a bare sample and, over one or more angles of incidence, a Cauchy film fit (`n(λ) = A + B/λ²`, thickness `d`) on a substrate given as a constant or as an n/k table. The physics lives in `polarisation_ui/core/spectro_ellipsometry.py`.

---

## Installation

### Production (from GitHub)

```bash
pip install git+https://github.com/cckssr/polarisation-ui.git
```

To pin to a specific release:

```bash
pip install git+https://github.com/cckssr/polarisation-ui.git@v1.0.0
```

The production wheel does **not** include the mock Arduino simulator or test utilities, so `--simulate` needs a source checkout (development installation below).

### Development Installation

```bash
git clone https://github.com/cckssr/polarisation-ui.git
cd polarisation-ui

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -e ".[dev]"
```

The `dev` extras install `ruff`, `pytest`, `pytest-qt`, and `build`. The mock Arduino simulator is included in editable installs and is used automatically by the test suite.

The Avantes driver (`avantes_usb`, from the sibling `spectrum-ui` project, MIT) is bundled in this repository and installed with the app, together with its `pyusb` dependency. On Windows `pyusb` also needs a libusb 1.0 DLL: put `libusb-1.0.dll` on the `PATH` or set `AVANTES_LIBUSB` to its path. To update the bundled copy, replace `avantes_usb/` with `../spectrum-ui/avantes-driver/src/avantes_usb/`.

`--simulate` uses a simulated spectrometer and needs neither the device nor libusb.

---

## Usage

```bash
# Launch full measurement UI (connects to real hardware on first run)
polarisation-ui

# Launch the reduced lab-course interface ("Praktikum": no encoder debug, no calibration windows)
polarisation-ui --profile student

# Run without hardware on simulated devices (Arduino, KDC101, PM400, spectrometer)
polarisation-ui --simulate

# Launch encoder debug window only (SCPI terminal, diagnostics)
polarisation-ui --debug-only
```

The main window has the device panels (Arduino, sample and detector stage, KDC101, detector PD-TIA/PM400) in the left dock, the live readouts with the gain buttons, measurement control and saving in the right dock, the experiment tabs in the centre and the event log at the bottom. Docks can be collapsed from the toolbar; the layout is remembered per profile, F11 toggles full screen. The toolbar switches between the `Experte` and `Praktikum` profiles at run time (devices are reconnected). Select the serial port of the Arduino Nano ESP32 in the Arduino panel and click Verbinden; the default baud rate is 115200.

**Photodetector id.** The Arduino stores the id of the PD-TIA it is wired to in its flash (firmware ≥ 2.2.0, `CONF:PDTIA:ID`). On connect the detector panel selects that PD-TIA and its newest calibration profile (from `~/.config/polarisation-ui/detector_profiles` or the profiles shipped in `polarisation_ui/calibrations/`; a user file of the same name wins); picking another PD-TIA while connected writes it to the Arduino. The ids on offer come from `pdtia.device_ids` in `config.json`.

**Dark current (Dunkelstrom nullen).** With the detector covered, one tare measures the dark offset of all four PD-TIA gain stages in a row: it switches to each stage, waits `pdtia.dark_tare.settle_ms` for the amplifier to settle, averages `pdtia.dark_tare.samples_per_gain` readings and finally returns to the previous stage (AUTO gain pauses meanwhile). From then on the offset of the active stage is subtracted, so a manual or AUTO gain change needs no new tare. _Offset zurücksetzen_ clears all stages.

**Student guide (Anleitung).** The toolbar action _Anleitung_ shows a step-by-step guide at the top of the right dock, where status messages cannot cover it. It names the active experiment and the step ("Malus · Schritt 4 von 9"), explains it, says what comes next and lists the problems that matter for this experiment: a dropped or lost Arduino link, a saturated detector, an encoder fault, a missing motorised polariser, a missing power calibration (Ellipsometrie) or unsaved points of another experiment. Steps: connect the Arduino, choose the group, choose the experiment tab, the setup of that experiment (photodetector, dark current, zero of the stages — only where the experiment needs it), start, record points, stop, save. The program stays open between experiments: after saving, the next tab asks for its own zero again where it needs one, while the connection, group, detector and dark current carry over, and _Ablauf_ unfolds the checklist and the state of every experiment of the session (saved, unsaved, not measured, waiting for a device). The controls of the current step get a frame and a light tint in the system highlight colour; _Zeigen_ opens the dock or tab page of that control, scrolls to it and shows the hint beside it, and _Überspringen_ skips an optional setup step for the current experiment. The guide follows the application state, so it never blocks anything. It is on in the `Praktikum` profile and off in `Experte` (`guide.enabled`).

### Spectroscopic Ellipsometry (Experte only)

The tab _Spektrale Ellipsometrie_ appears in the `Experte` profile once the spectrometer controller is available; the `Praktikum` profile hides it.

1. **Spektrometer**: _Suchen_ lists USB devices (or the Ethernet device at `spectrometer.host`), _Verbinden_ opens it; _Live-Spektrum_ shows the raw spectrum with the evaluation band and the full-scale line.
2. **Aufnahme**: integration time and averages by hand, or _Auto-Integration_, which first turns the analyser to the brightest of `spectrometer.auto_integration_angles` and then scales the integration time until the band peak reaches the target fraction of full scale.
3. **Dunkelspektrum**: a dark spectrum is valid only for the integration time and averages it was taken with and for `spectrometer.dark_max_age_min`. If the LED (or a shutter) is switched by a spectrometer digital output (_Lichtschalter_, `spectrometer.light_output_port`, `light_off_level`), darks are taken automatically: before a scan when due, and every `auto_dark_interval_min` during long scans. Without a light output the dark is taken by hand after a prompt to block the beam.
4. **Geometrie**: polariser azimuth P, analyser offset (follows P + 90° until edited), ambient index and the angle of incidence, either typed in or taken from the sample encoder after _AOI-Nullpunkt setzen_.
5. **Analysator-Scan**: needs a started measurement and a connected KDC101; the analyser steps from start to end, a spectrum is recorded per position, and Ψ/Δ update live. Each finished scan becomes a row in the table.
6. **Auswertung / Modell**: evaluation band and pixel binning; the Cauchy film fit runs in the background over the selected scans with the substrate from a constant or an n/k file (`wavelength_nm, n, k`).

_Speichern_ writes one row per scan and wavelength (Ψ, Δ, pseudo n/k, fit quality) and a sidecar `<file>_spectra.csv` with every raw and dark spectrum, so the evaluation can be repeated offline. Δ is only known up to its sign; the export metadata says so.

### Hardware-Free Testing (Developer Mode)

Run the mock Arduino simulator in one terminal:

```bash
python -m polarisation_ui.infrastructure.mocks.mock_arduino
# Prints: PTY Slave Path: /dev/ttys005
```

Then launch the UI — the mock PTY path appears automatically in the port list (registered via temp file). The simulator generates Malus-law-correct intensity curves. `polarisation-ui --simulate` does the same in one step and also simulates the KDC101 and the PM400.

### Power Calibration

The automated power-calibration wizard (menu → "Automatische Leistungskalibrierung") records (voltage, power) pairs for each PD-TIA gain stage and writes a `PowerCalibrationProfile` JSON. It supports two intensity actuators, selectable per run:

- **Polarisator** (default) — a KDC101 + PRM1-Z8 rotating polariser; intensity follows Malus's law.
- **ND-Filter** — an axial (rotary) variable neutral-density filter turned by a stepper motor, driven by a separate ESP32 + DRV8825 controller over USB serial (firmware in `src_nd_stepper/`, flash with `pio run -t upload`; pins, microstepping and optional home switch are set in `src_nd_stepper/src/config.h`). Positions are wheel angles in degrees; zero is only a reference, so negative angles are allowed (software travel limits default to ±360°, `CONF:MOT:LIM`). The _ND-Linearität_ tab of the automatic power calibration repeats scans (optionally alternating direction) and compares the OD-vs-angle straight-line fit, scan-to-scan scatter and forward/backward hysteresis against a tolerance. Sweep points are chosen in the _power_ domain (log- or linear-spaced target watts, inverted to wheel angle via the calibrated range scan) rather than in angle, with closed-loop bisection against the live PM400 reading to correct for wedge drift.

Three additional tabs support bringing the ND filter into service:

- **ND-Bereich** — scans the wheel across its range and derives the usable `[clear, dark]` angle range from the power-meter curve (persisted in `~/.config/polarisation-ui/auto_calibration_settings.json`).
- **Detektor-Vergleich** — cross-checks a second PM400 against the first across the calibrated ND range, to validate a reference meter before trusting it for PD-TIA calibration. Results export to a standalone JSON (not a calibration profile).
- **Gain-Prüfung** — after calibrating, verifies that every PD-TIA gain stage reports the same watts at a handful of power levels chosen from the overlap of adjacent `gain_auto_switch_power_W` windows in `config.json`.

Profiles carry optional `intensity_control` and `gain_crosscheck` metadata blocks describing how the run was performed; both are additive and ignored by older application versions and by `calibration_tool/analyze_detector.py`'s point-based fit.

---

## Configuration

The application is configured via `polarisation_ui/config.json`. German UI strings (`ui`, `messages`), profiles, plot colours and all tunable parameters are top-level sections. The `"version"` key at the root is managed automatically by CI.

### Key Configuration Parameters

| Key path                            | Type   | Default                           | Description                                             |
| ----------------------------------- | ------ | --------------------------------- | ------------------------------------------------------- |
| `application.name`                  | string | `"Polarisation UI"`               | Application name (log files, Qt application name)       |
| `application.profile`               | string | `"student"`                       | Start profile: `expert` or `student` (Praktikum)        |
| `application.window_mode`           | string | `"maximized"`                     | Start mode: `maximized`, `fullscreen` or `normal`       |
| `debug.level_default`               | string | `"info"`                          | Log level: `verbose`, `info`, `error`, `off`            |
| `connection.max_retry_attempts`     | int    | `10`                              | Serial reconnect attempts before giving up              |
| `connection.backoff_delays_ms`      | list   | `[1000, 2000, 4000, 8000, 15000]` | Exponential backoff sequence                            |
| `timers.acquisition_timer_interval` | int    | `100`                             | Polling interval in ms (10 Hz)                          |
| `timers.gui_update_interval`        | int    | `200`                             | UI refresh interval in ms                               |
| `acquisition.det_averages`          | int    | `5`                               | Circular average window for detector angle              |
| `acquisition.samp_averages`         | int    | `5`                               | Circular average window for sample angle                |
| `acquisition.sample_stage_inverted` | bool   | `true`                            | Invert Encoder A direction                              |
| `acquisition.spike_filter_enabled`  | bool   | `false`                           | Drop readings that jump more than `spike_max_delta_deg` |
| `pdtia.dark_tare.samples_per_gain`  | int    | `10`                              | Readings averaged per gain stage in a dark tare         |
| `pdtia.dark_tare.settle_ms`         | int    | `300`                             | Wait after each gain switch before averaging            |
| `save.base_folder`                  | string | `"Polarisation"`                  | Root export folder name                                 |
| `save.weekday_names`                | list   | `["Mo", "Di", …, "So"]`           | Weekday prefix of the group folder (Monday to Sunday)   |
| `guide.enabled`                     | bool   | `false` (`true` for `student`)    | Show the student guide at startup                       |

Further sections: `ui.<form>` holds the German texts of every Designer form by object name, `messages.<area>` the status and error texts, `guide.experiments` the setup steps and problems of each experiment, `guide.targets` / `guide.tab_targets` / `guide.issue_targets` the controls each guide step or problem frames (`"<root>.<objectName>"`, texts in `ui.guide_panel`), `profiles.<name>` the tabs and widgets a profile hides (`hidden_tabs`, `hidden_widgets`), the docks it closes at startup but keeps available (`closed_docks`) plus text `overrides`, and `plot_colors` the curve colours (plot backgrounds follow the system light/dark palette). After editing texts, run `polarisation_ui/pyqt/pyuic.sh` so the Designer forms show them too.

**Design check without hardware or devices:** `python -m polarisation_ui.pyqt.preview <form> --watch` shows a Designer form with the configured texts (no argument: choose the form in a dialog) and reloads it when the `.ui` file or `config.json` is saved. It needs only PySide6 and loads nothing from the infrastructure layer. Qt Creator opens `pyproject.toml` as a Python project (`[tool.pyside6-project]`); _Run_ starts this preview. Add new forms to that file list.

Override the config at runtime by placing a custom `config.json` in the current working directory — it takes priority over the bundled one.

---

## Architecture

The application is organised into three strictly separated layers:

```ascii
┌──────────────────────────────────────────────────────────────────────────────┐
│  polarisation_ui                                                             │
│                                                                              │
│  ┌────────────────┐   ┌──────────────────────┐   ┌────────────────────────┐  │
│  │ ui/.           │──▶│ infrastructure/      │──▶│ core/                  │  │
│  │                │   │                      │   │                        │  │
│  │   windows/     │   │   device_manager     │   │   models.py            │  │
│  │   widgets/     │   │   devices/           │   │   power_calibration.py │  │
│  │   controllers/ │   │     dual_encoder     │   │   exceptions.py        │  │
│  │   dialogs/     │   │     kdc101_polariser │   │   utils.py             │  │
│  └────────────────┘   │     pm400            │   └────────────────────────┘  │
│         │             │   serial_device      │                               │
│         └────────────▶│   qt_threads         │                               │
│                       │   config, logging    │                               │
│                       │   save_service       │                               │
│                       │   session_journal    │                               │
│                       └──────────────────────┘                               │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Allowed dependencies:** `ui → infrastructure → core`, `ui → core` directly when needed.

**Forbidden:** `core → ui`, `core → infrastructure`, `infrastructure → ui`.

**Qt (PySide6)** is allowed only in `ui/` and `infrastructure/qt_threads.py`.

**Core** is pure Python — no Qt, no serial, no hardware I/O.

### Data Flow

```ascii
Arduino Nano ESP32 (SCPI 2.2.0 over USB serial)
  ↓
DualEncoderArduino  ← parses SCPI responses, drives ADCClient
  ↓
GoniometerDeviceManager  ← connection lifecycle, auto-reconnect
  ↓
DataController  ← QTimer 10 Hz, circular angle averaging, Qt signals
  ↓
Qt signals: angles_updated, intensity_updated, diagnostics_updated,
            error_occurred, retry_connecting, reconnect_succeeded,
            connection_lost, measurement_started/stopped
  ↓
Controllers → MainWindow panels, PlotTabBase subclasses (MalusTab, BrewsterTab, WaveplateTab, EllipsometryTab, PowerDriftTab, SpectralEllipsometryTab)
```

### Testing

The test suite runs against `MockArduino` — a PTY-based SCPI 2.2.0 simulator that produces Malus-law-correct intensity without real hardware.

```bash
# All tests
QT_QPA_PLATFORM=offscreen .venv/bin/pytest tests/ -v

# Infrastructure tests only
.venv/bin/pytest tests/infrastructure/ -v

# With coverage
.venv/bin/pytest --cov=polarisation_ui --cov-report=term-missing
```

---

## Development

### Prerequisites

- Python 3.10+
- PlatformIO (for firmware builds): `pip install platformio`
- A Unix-like OS for PTY-based tests (macOS / Linux); Windows is supported for the UI but not for the mock simulator

### Project Layout

```ascii
polarisation-ui/
├── polarisation_ui/          # Main Python package
│   ├── core/                 # Pure Python — models, services, exceptions
│   ├── infrastructure/       # Device I/O, config, logging, Qt threads
│   │   ├── devices/          # Encoder, ADC, and optional-module adapters
│   │   ├── mocks/            # MockArduino + mock devices + port registry (dev/test)
│   │   └── modules/          # HostModule protocol + ModuleRegistry singleton
│   ├── pyqt/                 # Qt Designer forms (*.ui), generated ui_*.py, pyuic.sh, preview
│   └── ui/                   # PySide6 windows, controllers, panels, tabs, profiles
│       ├── controllers/      # Connection, KDC101, PM400, spectrometer, detector, measurement, session
│       ├── widgets/panels/   # Dock panels (one Designer form each)
│       └── widgets/tabs/     # Experiment tabs: malus, brewster, waveplate, ellipsometry, power drift, spectral ellipsometry
├── calibration_tool/         # Sibling app — KDC101 encoder calibration
├── src_arduino/              # PlatformIO firmware (Arduino Nano ESP32)
├── tests/                    # pytest suite
├── docs/                     # Technical docs (SCPI reference, encoder debugging)
└── pyproject.toml
```

### Code Style

```bash
ruff format polarisation_ui tests        # format
ruff format --check polarisation_ui tests  # check only (used in CI)
ruff check polarisation_ui tests         # lint
```

### Versioning

Versions follow [PEP 440](https://peps.python.org/pep-0440/) / [Semantic Versioning](https://semver.org/):
`MAJOR.MINOR.PATCH` with optional prerelease suffix (`1.2.3a1`, `1.2.3b2`, `1.2.3rc1`).

To cut a new release, use the **Version Bump** workflow in GitHub Actions:

1. Go to **Actions → Version Bump → Run workflow**
2. Select bump type (`major` / `minor` / `patch`) and optional prerelease suffix
3. The workflow updates `pyproject.toml`, `polarisation_ui/__init__.py`, and `polarisation_ui/config.json`, commits, and pushes a `vX.Y.Z` tag
4. The **Release** workflow fires on the tag and publishes a GitHub Release with wheel and sdist attached

Version is kept in sync across three files automatically:

- `pyproject.toml` — `version = "X.Y.Z"`
- `polarisation_ui/__init__.py` — `__version__ = "X.Y.Z"`
- `polarisation_ui/config.json` — `{"version": "X.Y.Z", ...sections...}`

---

## Roadmap

### Implemented

- **Malus's Law** — `I = I₀ cos²(θ)`: live cos² fit, peak readout, manual point capture to measurement table, CSV export
- **Brewster's Angle** tab — sample scan, intensity vs. angle display, p/s polarisation selection
- **Wave Plate (λ/4, λ/2)** tab — KDC101-driven automated angle sweep; records averaged intensity vs. waveplate angle; exports with `qwp`/`hwp` filename token and sweep metadata
- **Ellipsometry** tab — rotating-analyser ellipsometry (RAE): manual or KDC101-driven analyser sweep at a hand-set angle of incidence, live `I(A) = I₀(1 + α·cos2A + β·sin2A)` fit → (Ψ, Δ) per AOI, multi-AOI series with pseudo-(n, k), and a bare-substrate / film-on-substrate optical-model fit (see [Ellipsometry](#ellipsometry) below)
- **Spectroscopic ellipsometry** tab (Experte) — Avantes spectrometer as detector, KDC101-driven analyser scan, Ψ(λ)/Δ(λ), pseudo n(λ)/k(λ), Cauchy film fit, automatic dark spectra through a spectrometer digital output, auto integration, raw-spectra export (see [Spectroscopic Ellipsometry](#spectroscopic-ellipsometry-experte-only))
- **KDC101 motorised stage** — pylablib driver (`KDC101Polariser`): connect by serial number, home, move_to, get_position_deg, enable; `KDC101ModuleAdapter` wires it into `ModuleRegistry`; `MockKDC101Polariser` for headless tests
- **Plot-Tab extensibility** — `PlotTabBase` + `TabRegistry`; new experiments register as subclasses in `ui/widgets/tabs/`
- **Session journal** — append-only CSV autosave with `fsync` for crash-safe data recovery
- **Module registry** — `HostModule` protocol + `ModuleRegistry` singleton; tabs gate on required modules (e.g. `kdc101`)

### Planned: Additional Polarisation Experiments

Brewster's angle, wave plates (λ/4, λ/2), and ellipsometry are already
implemented — see `BrewsterTab` / `WaveplateTab` / `EllipsometryTab` in the
Implemented list above. Each experiment below is a still-planned
`PlotTabBase` subclass to be registered in `polarisation_ui/ui/widgets/tabs/`.
All would work in manual mode immediately; automated scanning can reuse the
KDC101-driven sweep pattern already implemented in `WaveplateTab`.

| Experiment                                      | Physics                         | Key Observable                                                                       |
| ----------------------------------------------- | ------------------------------- | ------------------------------------------------------------------------------------ |
| **Optical Rotation (chiral media)**             | Biot: `[α] = α / (l·c)`         | Specific rotation of sugar solutions at varying concentration                        |
| **Fresnel Coefficients**                        | `Rs`, `Rp` vs incidence angle   | Experimental verification with adjustable refractive-index fit overlay               |
| **Birefringence / wave plate characterisation** | Retardance `Γ` from ellipticity | Characterise unknown wave plates beyond fixed λ/4, λ/2 (full-wave, custom retarders) |

#### Optical Rotation (Detail)

Fill a cuvette of known path length `l` with a sugar solution of concentration `c`. Set the analyser (Encoder B) to the intensity minimum (null method) — the rotation angle directly gives the optical activity. Repeat at multiple concentrations and apply Biot's law to determine the specific rotation `[α]_λ`. This experiment requires stable monochromatic illumination.

### Planned: Infrastructure

| Feature          | Description                                         |
| ---------------- | --------------------------------------------------- |
| HDF5/Zarr export | Optional dense export for large angle-scan datasets |

---

## Contributing

1. Fork the repository
2. Create a feature branch: `git checkout -b feat/my-feature`
3. Follow the 3-layer architecture (violations are architecture failures, not style issues)
4. Run formatters and linters: `ruff format polarisation_ui tests && ruff check polarisation_ui tests`
5. Run the full test suite: `QT_QPA_PLATFORM=offscreen pytest tests/`
6. Open a PR — the CI workflow runs automatically on push

**Commits:** one commit per phase (a self-contained step, or one logical change), after `ruff format`, `ruff check`, `prettier` on changed Markdown/JSON and a passing test suite. Messages follow [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): imperative subject`, e.g. `feat(malus): add cos² fit overlay` or `fix(calibration): apply profiles to the raw voltage`. Types: `feat`, `fix`, `refactor`, `perf`, `test`, `docs`, `build`, `ci`, `chore`, `style`; breaking changes get `!` and a `BREAKING CHANGE:` footer.

**New experiments:** Follow the `New Feature Workflow` in `CLAUDE.md` — define a dataclass in `core/models.py`, add a service method, implement a `PlotTabBase` subclass in `ui/widgets/tabs/`, and register it in `TabRegistry`.

---

## License

Apache License 2.0 — see [LICENSE](LICENSE). The vendored PM400 driver (`polarisation_ui/infrastructure/modules/pm400.py`, from PyMeasure) keeps its MIT notice.

---
