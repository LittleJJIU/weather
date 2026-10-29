# weather-api scripts

Run commands from `backend/weather-api` with Python's module form so the
application package and local `.env` resolve consistently.

## Administration

```powershell
python -m scripts.admin.create_db
python -m scripts.admin.init_admin
```

## Demo data

```powershell
python -m scripts.data.generate_demo_data
python -m scripts.data.generate_demo_data --clean
```

## Maintenance

These commands delete runtime data and must be invoked explicitly.

```powershell
python -m scripts.maintenance.clear_events
python -m scripts.maintenance.clear_images --dir uploads
python -m scripts.maintenance.reset_database
python -m scripts.maintenance.reset_redis
```

## Simulation diagnostics

The API invokes `scripts.simulation.generate_sim_video` automatically. The
other modules are manual diagnostics:

```powershell
python -m scripts.simulation.check_metadrive
python -m scripts.simulation.metadrive_standalone
```
