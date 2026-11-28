# Rebuild the editable installation after the rename

An editable installation registers both import paths and console scripts. The
previous distribution, `cyrano-hoard`, registers only `cyrano_hoard`. After the
source rename that package forwards to `boltagon_hoard`, which the old
editable finder cannot see from another directory. Reinstall the editable
distribution whenever switching between the two layouts.

## Windows offline procedure

Use a PowerShell session with `$repo` set to the absolute source checkout,
`$python` to the absolute `Scripts\python.exe` of its existing voice venv, and
`$wheels` to an absolute local directory containing only
`setuptools-84.2.1-py3-none-any.whl`. Its SHA-256 is
`ca140b45d5325a9478f880e351484f62fef15f336462e449ca0c03c873d589c2`.
Verify the wheel before installing. Set `$env:PIP_CONFIG_FILE = 'NUL'` in that
session to ignore configured indexes and find-links. The target venv needs pip with PEP 660
support and its existing application dependencies. Pip uses the wheel in a
temporary build environment and leaves the target's runtime dependencies
alone. The wheel can be staged from a previously downloaded pip HTTP cache
response after verifying its filename and hash.

Stop voice processes before switching. With the renamed source checked out,
remove the old distribution before installing the new one. Both distributions
own the legacy console scripts, so the removal has to happen first.

```powershell
& $python -I -m pip --isolated uninstall --yes cyrano-hoard; if ($LASTEXITCODE) { throw 'Could not uninstall cyrano-hoard' }; & $python -I -m pip --isolated install --no-index --no-cache-dir --no-deps --find-links $wheels --force-reinstall -e $repo; if ($LASTEXITCODE) { throw 'Could not install boltagon-hoard' }
```

From a directory outside the checkout, both packages should import and
`Scripts` should contain `boltagon-hoard.exe`, `boltagon-mcp.exe`,
`cyrano-hoard.exe`, and `cyrano-mcp.exe`. Restart the service using its usual
launcher if it was running before the change.

## Restore the previous layout

Stop the service again if it was restarted. Replace `$previous` with the
exact commit of the pre-rename checkout. Run the following line with the same
paths and verified wheel.

```powershell
git -C $repo reset --keep $previous; if ($LASTEXITCODE) { throw 'Could not restore the previous checkout' }; & $python -I -m pip --isolated uninstall --yes boltagon-hoard; if ($LASTEXITCODE) { throw 'Could not uninstall boltagon-hoard' }; & $python -I -m pip --isolated install --no-index --no-cache-dir --no-deps --find-links $wheels --force-reinstall -e $repo; if ($LASTEXITCODE) { throw 'Could not restore cyrano-hoard' }
```

Check that `cyrano_hoard` imports and both Cyrano launchers work from outside
the checkout. Restart the service using its previous launcher if it was
running before the change.
