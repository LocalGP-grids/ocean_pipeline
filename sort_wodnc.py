# usage: python sort_wod.py <origin dir> [<target dir>]
# origin dir should be a flat folder of single-cast WOD netCDF files (wod_*.nc), for example experiments/wod
# target dir is where the YYYY_MM folders go; if omitted, they are made inside origin dir.
# Each .nc file is MOVED (not copied) to <target dir>/YYYY_MM/, based on its 'time' variable.
# YYYY_MM folders are created only when the first file for that month turns up.
# Safe to re-run: files already sorted into subfolders are not touched, and nothing is ever overwritten.

import datetime, glob, math, os, shutil, sys
from scipy.io import netcdf_file    # WOD single-cast files are classic netCDF3, which scipy reads directly

# 'time' in WOD netCDF is a double, in days since this date (UTC)
WOD_EPOCH = datetime.datetime(1770, 1, 1)

source_dir = sys.argv[1]
if len(sys.argv) > 2:
    target_base_dir = sys.argv[2]
else:
    target_base_dir = source_dir

n_moved = 0
n_skipped = 0

# only look at .nc files sitting directly in source_dir, not in subfolders
for filepath in sorted(glob.glob(os.path.join(source_dir, '*.nc'))):

    # read the time variable
    try:
        nc = netcdf_file(filepath, 'r', mmap=False)
        time_shape = nc.variables['time'].shape
        time_value = nc.variables['time'].getValue() if time_shape == () else None
        nc.close()
    except Exception as e:
        print(f'cant read time, not sorting {filepath}: {e}')
        n_skipped += 1
        continue

    # a file with many times in it isn't a single cast (example: the ocldb*.nc index file WOD ships with each download)
    if time_value is None:
        print(f'time is not a single value (shape {time_shape}), not sorting {filepath}')
        n_skipped += 1
        continue

    # convert days since 1770-01-01 to a calendar date
    try:
        days = float(time_value)
        if math.isnan(days):
            raise ValueError('time is NaN')
        date = WOD_EPOCH + datetime.timedelta(days=days)
    except Exception as e:
        print(f'bad timestamp, cant sort {filepath}: {e}')
        n_skipped += 1
        continue

    month_dir = os.path.join(target_base_dir, f'{date.year:04d}_{date.month:02d}')
    os.makedirs(month_dir, exist_ok=True)

    destination = os.path.join(month_dir, os.path.basename(filepath))
    if os.path.exists(destination):
        print(f'{destination} already exists, not sorting {filepath}')
        n_skipped += 1
        continue

    shutil.move(filepath, destination)
    n_moved += 1

print(f'done: moved {n_moved} files, skipped {n_skipped}')
