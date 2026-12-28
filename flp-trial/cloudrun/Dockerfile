FROM python:3.12-slim

WORKDIR /app

COPY flp-trial/cloudrun/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY flp-builder/scripts/build_flp.py /app/flp-builder/scripts/build_flp.py
COPY flp-builder/scripts/build_midi.py /app/flp-builder/scripts/build_midi.py
COPY flp-builder/scripts/midi_to_flp.py /app/flp-builder/scripts/midi_to_flp.py
COPY flp-builder/scripts/sample_guard.py /app/flp-builder/scripts/sample_guard.py
COPY flp-builder/presets /app/flp-builder/presets
COPY flp-builder/templates/Template.flp /app/flp-builder/templates/Template.flp
COPY flp-builder/schemas/project_schema.json /app/flp-builder/schemas/project_schema.json
COPY flp-builder/prompts/system_prompt.md /app/flp-builder/prompts/system_prompt.md
COPY flp-builder/projects/solaris_uplift_v13.json /app/flp-builder/projects/solaris_uplift_v13.json
COPY flp-builder/manifests/papirun_generation_manifest.json /app/flp-builder/manifests/papirun_generation_manifest.json
COPY flp-builder/manifests/samples_manifest.json /app/flp-builder/manifests/samples_manifest.json
COPY flp-trial/cloudrun /app/flp-trial/cloudrun

ENV PYTHONUNBUFFERED=1
ENV GCS_FX_BUCKET=dj-workspace-flp-assets
ENV GCS_FX_PREFIX=fx_presets
ENV DRIVE_FOLDER_ID=1AkQ6OFDqvzb7Ynz54jeej6d_Fp-2C6lA
ENV TRACK_COUNT=3

CMD ["python", "/app/flp-trial/cloudrun/main.py"]
