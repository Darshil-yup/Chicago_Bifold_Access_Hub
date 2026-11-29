# deploy/vendor

## nssm.exe

`install.ps1` registers the Hub as a Windows service using **NSSM**
(the Non-Sucking Service Manager), which is public domain.

It is **not** downloaded automatically. Get it once and drop it here:

1. Download the latest release zip from https://nssm.cc/download
2. Extract `win64/nssm.exe`
3. Place it at `deploy/vendor/nssm.exe`

Alternatively install NSSM so `nssm` is on PATH (e.g. `choco install nssm`);
`install.ps1` will use that if `deploy/vendor/nssm.exe` is absent.

`nssm.exe` is intentionally git-ignored - see `.gitignore`.
