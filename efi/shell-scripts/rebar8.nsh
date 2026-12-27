@echo -off
echo "[Step 1/2] Connecting NVMe ESP and running upstream NVPermissive unlock..."
connect -r
NVPermissiveEFI.efi pcie-gen2
echo "[Step 2/2] Running NvReBar90HX.efi 8g (8 GiB BAR1 Relocation + Witness Check)..."
NvReBar90HX.efi 8g
echo "When ready to enter Windows with 8 GiB ReBAR, type: bootwin"
