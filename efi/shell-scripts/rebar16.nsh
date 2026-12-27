@echo -off
echo "[Step 1/2] Connecting NVMe ESP and running upstream NVPermissive unlock (PLMs + Compute + 3D + 50 RT Cores + Gen2 x16)..."
connect -r
NVPermissiveEFI.efi pcie-gen2
echo "[Step 2/2] Running NvReBar90HX.efi 16g (16 GiB BAR1 Relocation + Witness Check)..."
NvReBar90HX.efi 16g
echo "When ready to enter Windows with 16 GiB ReBAR, type: bootwin"
