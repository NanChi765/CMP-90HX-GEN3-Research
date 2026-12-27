@echo -off
echo "Searching fs0..fs19 for Windows Boot Manager (\EFI\Microsoft\Boot\bootmgfw.efi)..."
for %i in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9 fs10 fs11 fs12 fs13 fs14 fs15 fs16 fs17 fs18 fs19
  if exist %i:\EFI\Microsoft\Boot\bootmgfw.efi then
    echo "Chainloading %i:\EFI\Microsoft\Boot\bootmgfw.efi ..."
    %i:\EFI\Microsoft\Boot\bootmgfw.efi
  endif
endfor
echo "Not found yet; connecting storage controllers once and retrying..."
connect -r
for %i in fs0 fs1 fs2 fs3 fs4 fs5 fs6 fs7 fs8 fs9 fs10 fs11 fs12 fs13 fs14 fs15 fs16 fs17 fs18 fs19
  if exist %i:\EFI\Microsoft\Boot\bootmgfw.efi then
    %i:\EFI\Microsoft\Boot\bootmgfw.efi
  endif
endfor
