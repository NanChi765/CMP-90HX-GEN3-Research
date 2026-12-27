@echo -off
echo "[Auto] Connecting NVMe ESP and running upstream NVPermissive unlock..."
connect -r
NVPermissiveEFI.efi pcie-gen2
echo "[Auto] Relocating BAR1 to 16 GiB (16384 MiB)..."
NvReBar90HX.efi 16g
if not %lasterror% == 0 then
  echo "NvReBar90HX returned an error (rolled back safely). Staying in Shell."
  goto END
endif
echo "[Auto] Chainloading Windows Boot Manager..."
bootwin
:END
