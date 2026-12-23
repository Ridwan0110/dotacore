# VARIABLES.md

This file documents all the variables (including environment) that is used as config in the application.

# Config Variables:

## Required Config Variables:
> **NOTE:** No required config variables are present

## Optional Config Variables
- `api.provider`: Active Dota 2 match data API provider (`opendota` or `stratz`; default: `opendota`), stored in `~/.dotacore/config.yaml`

# Environment Variables:

## Required Environment Variables
> **NOTE:** No required environment variables are present

## Optional Environment Variables
- `DOTACORE_API_PROVIDER`: One-shot runtime override for `api.provider` (`opendota` or `stratz`)
- `DOTACORE_CONFIG_DIR`: Directory containing DotaCore user config and encrypted credentials vault (default: `~/.dotacore`)
- `DOTACORE_CONFIG_FILE`: Explicit path override for the user config file (default: `~/.dotacore/config.yaml`)
- `DOTACORE_CREDENTIALS_FILE`: Explicit path override for the encrypted credentials vault (default: `~/.dotacore/credentials.enc.json`)
- `DOTACORE_MASTER_PASSWORD`: Master password used to encrypt or unlock the local credentials vault when OS keyring is unavailable or `--backend vault` is selected
- `DOTACORE_UI`: Frontend interface to launch (default: `cli`)
- `OPENDOTA_API_KEY`: OpenDota API key for authenticated API requests (runtime override over stored `opendota_api_key`)
- `STRATZ_API_KEY`: Stratz API key for authenticated API requests (runtime override over stored `stratz_api_key`)
