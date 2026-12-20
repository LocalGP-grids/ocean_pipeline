# usage: python sort_wodnc.py <origin dir> [<target dir>] [--workers N]
# origin dir should be a flat folder of single-cast WOD netCDF files (wod_*.nc), for example experiments/wod
# target dir is where the YYYY_MM folders go; if omitted, they are made inside origin dir.
# Each .nc file is MOVED (not copied) to <target dir>/YYYY_MM/, based on its 'time' variable.
# YYYY_MM folders are created only when the first file for that month turns up.
# Safe to re-run: files already sorted into subfolders are not touched, and nothing is ever overwritten.
#
# The files are shared out among several worker processes, which each read and move their own files at the same time.
# By default there is one worker per CPU this job is allowed to use (under slurm, that is the number of CPUs you asked for);
# use --workers to pick a different number. --workers 1 does the files one at a time.

import argparse, datetime, functools, glob, math, multiprocessing, os, shutil
from scipy.io import netcdf_file    # WOD single-cast files are classic netCDF3, which scipy reads directly

# 'time' in WOD netCDF is a double, in days since this date (UTC)
WOD_EPOCH = datetime.datetime(1770, 1, 1)

def sort_one_file(filepath, target_base_dir):
    # move one .nc file into <target_base_dir>/YYYY_MM/. This is the job each worker does, over and over.
    # returns None if the file was moved, or a message saying why it was left where it is.

    # read the time variable
    try:
        nc = netcdf_file(filepath, 'r', mmap=False)
        time_shape = nc.variables['time'].shape
        time_value = nc.variables['time'].getValue() if time_shape == () else None
        nc.close()
    except Exception as e:
        return f'cant read time, not sorting {filepath}: {e}'

    # a file with many times in it isn't a single cast (example: the ocldb*.nc index file WOD ships with each download)
    if time_value is None:
        return f'time is not a single value (shape {time_shape}), not sorting {filepath}'

    # convert days since 1770-01-01 to a calendar date
    try:
        days = float(time_value)
        if math.isnan(days):
            raise ValueError('time is NaN')
        date = WOD_EPOCH + datetime.timedelta(days=days)
    except Exception as e:
        return f'bad timestamp, cant sort {filepath}: {e}'

    # exist_ok means it is fine if another worker made this folder a moment ago
    month_dir = os.path.join(target_base_dir, f'{date.year:04d}_{date.month:02d}')
    os.makedirs(month_dir, exist_ok=True)

    destination = os.path.join(month_dir, os.path.basename(filepath))
    if os.path.exists(destination):
        return f'{destination} already exists, not sorting {filepath}'

    try:
        shutil.move(filepath, destination)
    except Exception as e:
        return f'could not move {filepath}: {e}'
    return None

def cpus_available():
    # how many CPUs this job may use. Under slurm this is what was requested, not everything on the node.
    try:
        return len(os.sched_getaffinity(0))    # linux only
    except AttributeError:
        return os.cpu_count()                  # mac, windows

# python needs this 'if' around the main part of any script that starts worker processes,
# so that the workers can load the function above without starting the whole sort over again themselves.
if __name__ == '__main__':

    parser = argparse.ArgumentParser()
    parser.add_argument("source_dir", type=str, help="flat folder of single-cast WOD netCDF files")
    parser.add_argument("target_base_dir", type=str, nargs='?', default=None, help="where the YYYY_MM folders go; default is inside source_dir")
    parser.add_argument("--workers", type=int, default=cpus_available(), help="how many files to work on at once; default is one per CPU available to this job")
    args = parser.parse_args()

    source_dir = args.source_dir
    target_base_dir = args.target_base_dir
    if target_base_dir is None:
        target_base_dir = source_dir

    # only look at .nc files sitting directly in source_dir, not in subfolders
    filepaths = sorted(glob.glob(os.path.join(source_dir, '*.nc')))
    print(f'found {len(filepaths)} .nc files in {source_dir}; sorting with {args.workers} workers', flush=True)

    n_moved = 0
    n_skipped = 0

    # hand the files out to the workers, 200 at a time, and collect each file's result as it comes back (in no particular order).
    sort_into_target = functools.partial(sort_one_file, target_base_dir=target_base_dir)
    with multiprocessing.Pool(args.workers) as pool:
        for problem in pool.imap_unordered(sort_into_target, filepaths, chunksize=200):
            if problem is None:
                n_moved += 1
            else:
                print(problem, flush=True)
                n_skipped += 1
            if (n_moved + n_skipped) % 10000 == 0:
                print(f'{n_moved + n_skipped} of {len(filepaths)} files done', flush=True)

    print(f'done: moved {n_moved} files, skipped {n_skipped}')
