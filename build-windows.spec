# PyInstaller recipe. Build on Windows using the project's Python environment.
# One file: the EXE extracts Python, Tcl/Tk, and iperf3 on launch.
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH)
# NumPy 2 loads these from the C extension, so Analysis does not see the imports.
hidden = [name for name in collect_submodules('numpy._core') if '.tests' not in name]
hidden += collect_submodules('numpy.dtypes')
hidden += ['numpy.exceptions', 'numpy._globals']
iperf_dir = Path(r'D:\iperf3.16_64')
iperf_names = ['iperf3.exe', 'cygwin1.dll', 'cygcrypto-3.dll', 'cygz.dll']
missing = [name for name in iperf_names if not (iperf_dir / name).is_file()]
if missing:
    raise SystemExit(f'Missing iperf3 files in {iperf_dir}: {", ".join(missing)}')
datas = [(str(root / 'report_assets' / name), 'report_assets')
         for name in ('report.html', 'report.css', 'report.js')]
datas += [(str(iperf_dir / name), 'iperf3') for name in iperf_names]
a = Analysis(
    [str(root / 'desktop_entry.py')],
    pathex=[str(root)],
    binaries=[], datas=datas, hiddenimports=hidden, hookspath=[],
    hooksconfig={'matplotlib': {'backends': ['TkAgg', 'Agg']}},
    runtime_hooks=[], excludes=[], noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name='IperfMonitor',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False)
