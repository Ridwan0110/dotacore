# commands.md
I note some commands that might come handy. Nothing is related to the codebase.

## Test Direct GitHub Installation:
```bash
python -m venv "$env:TEMP\dotacore_test"
& "$env:TEMP\dotacore_test\Scripts\pip.exe" install https://github.com/Ridwan0110/dotacore/releases/download/v0.8.0/dotacore-0.8.0-py3-none-any.whl
& "$env:TEMP\dotacore_test\Scripts\dotacore.exe" --version
Remove-Item -Recurse -Force "$env:TEMP\dotacore_test"
```

## Docker Build Cache Remove
- `docker builder prune --force`
- `docker system prune --all --volumes --force` (Very aggressive)

## Docker Build & Push
- Docker build command: `docker build -t ghcr.io/ridwan0110/dotacore:<version> .`
- Add `latest` tag in docker images: `docker tag ghcr.io/ridwan0110/dotacore:<version> ghcr.io/ridwan0110/dotacore:latest`
- Push to ghcr.io: `docker push ghcr.io/ridwan0110/dotacore:<version>`

## Other commands
- View dangling images in docker: `docker images -f 'dangling=true'`
