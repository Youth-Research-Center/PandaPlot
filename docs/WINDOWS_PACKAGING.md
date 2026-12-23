# Windows packaging

A Windows release is built in two steps:

1. `scripts/build_installer.py --standalone` compiles PandaPlot into a folder, `deployment/PandaPlot.dist`.
2. `scripts/build_windows_packages.py` packages that folder as a setup wizard or as a Microsoft Store package.

The **Build Release Installer** workflow does both. Linux and macOS releases are built directly by `build_installer.py`.

## Setup wizard

Install [Inno Setup](https://jrsoftware.org/isinfo.php) 6.3 or newer, then run:

```bash
uv run python scripts/build_installer.py --standalone
```

```bash
uv run python scripts/build_windows_packages.py setup --version v1.0.0
```

The result is `deployment/packages/PandaPlot-1.0.0-Setup.exe`. The wizard is defined in `packaging/windows/pandaplot.iss`:

| Step | Choice |
| --- | --- |
| Install mode | Only for me (no administrator rights) or all users |
| Licence | The text of `LICENSE`, which must be accepted |
| Location | `%LocalAppData%\Programs\PandaPlot` or `C:\Program Files\PandaPlot`, or any other folder |
| Additional tasks | Desktop shortcut, open `.pplot` files with PandaPlot |

It also adds a Start menu entry and an entry in **Settings → Apps**. Running a newer setup program upgrades the installed
version. Uninstalling keeps the user's settings and logs in `%UserProfile%\.pandaplot`.

For an unattended installation use `/VERYSILENT` with `/CURRENTUSER` or `/ALLUSERS`, and optionally `/DIR="..."`.

The setup program is not code signed, so SmartScreen warns about an unknown publisher when it is downloaded. Removing the
warning needs a code signing certificate.

## Microsoft Store

Registering a developer account is free, and the Store signs and hosts MSIX packages at no cost. It does not sign `.exe`
installers, so PandaPlot goes to the Store as an MSIX package and not as the setup wizard. The Store shows its own
installation interface: there is no licence page or choice of folder.

### One-time setup

1. Register at <https://storedeveloper.microsoft.com>. Starting anywhere else can lead to the older registration, which
   charges a fee. An organization needs a **company account**: have a D-U-N-S number or an official registration document
   ready, and an e-mail address on the organization's domain.
2. In [Partner Center](https://aka.ms/submitwindowsapp), create an MSIX app and reserve the name **PandaPlot**.
3. Open **Product management → Product identity** and copy the values into GitHub repository *variables*
   (**Settings → Secrets and variables → Actions → Variables**). They are public, not secrets.

   | Variable | Value in Partner Center |
   | --- | --- |
   | `MSIX_IDENTITY_NAME` | Package/Identity/Name |
   | `MSIX_PUBLISHER` | Package/Identity/Publisher (`CN=...`) |
   | `MSIX_PUBLISHER_DISPLAY_NAME` | Package/Properties/PublisherDisplayName |

### Each release

1. Run **Build Release Installer** with a version of at least `v1.0.0`; the Store does not accept a major version of 0.
   Until the variables are set, or for a `v0.x` version, the Store package is skipped. A pre-release suffix is not part of
   the Store version: `v1.2.0-rc1` and `v1.2.0` are both `1.2.0.0`.
2. Download the `pandaplot-store-package` artifact from the workflow run and upload the `.msix` file in a new submission.
3. The first submission also needs a description, screenshots, an age rating and price **Free**. Partner Center asks why
   the app needs `runFullTrust`: it is a desktop (Win32) application packaged as MSIX. It may also ask for a privacy policy.

To build the package locally, install the Windows SDK and use the values from Partner Center:

```bash
uv run python scripts/build_windows_packages.py msix --version v1.0.0 --identity-name "..." --publisher "CN=..." --publisher-display-name "..."
```
