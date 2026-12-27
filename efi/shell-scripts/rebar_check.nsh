@echo -off
echo "[Inspect] Connecting NVMe ESP, opening PLMs, then inspecting ReBAR geometry (0 BAR writes)..."
connect -r
NVPermissiveEFI.efi pcie-gen2
NvReBar90HX.efi inspect
