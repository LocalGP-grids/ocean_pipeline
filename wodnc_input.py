# Turn one month of single-cast WOD netCDF files (wod_*.nc, as sorted into YYYY_MM folders by sort_wod.py)
# into the same selected-profiles parquet file that argonc_input.py makes for Argo.
# usage: python wodnc_input.py --data_dir <a YYYY_MM folder> --year <YYYY> --month <M> --output_file <parquet file> [--depth_qc 0] [--temperature_qc 0] [--salinity_qc 0] [--append]
#
# WOD gives depth (z, meters, positive down), not pressure; pressure is computed here with TEOS-10 (gsw.p_from_z).
# WOD marks a missing measurement with -1e10; those are turned into NaN here.
#
# Level filtering: a level is kept only if depth (z), temperature and salinity all have a value (not NaN),
# and its WOD flag is acceptable for all three.
# Acceptable means 0 (WOD's 'accepted') unless --depth_qc, --temperature_qc or --salinity_qc say otherwise.
# The depth flags are what end up in the pressure_qc column of the output, since pressure is computed from depth.
# A profile with no levels left after that is rejected.
# The two functions just below are where the selection rules live.

## data selection flags
# 1: no Salinity variable in the file (some WOD casts are temperature only, so there is nothing to put in the salinity column)
# 2: no levels left after level filtering

import glob, os, pandas, argparse, numpy, datetime, gsw
from scipy.io import netcdf_file    # WOD single-cast files are classic netCDF3, which scipy reads directly
from helpers import helpers

WOD_EPOCH = datetime.datetime(1770, 1, 1)    # 'time' in WOD netCDF is days since this date (UTC)
WOD_MISSING = -1e10                          # value WOD writes where a measurement is missing
DUMMY_QC = -1                                # written as the QC value when the file has no flag variable for a measurement
DUMMY_FLOAT = -1                             # WOD casts have no Argo float number

def profile_flag(has_salinity):
    # per-profile selection: return 0 to keep the profile, or the sum of the data selection flags (see top of file) that it trips.
    flag = 0
    if not has_salinity:
        flag += 1
    ## add future per-profile tests here, each adding its own power of 2 to flag
    return flag

def level_is_bad(lvl_pres, lvl_pres_qc, lvl_temp, lvl_temp_qc, lvl_psal, lvl_psal_qc, args):
    # per-level selection: return True to drop the level, False to keep it.
    ## must have acceptable QC for depth, temperature and salinity
    ## (a file with no flag variable for one of these has DUMMY_QC there, which is not acceptable, so all its levels are dropped)
    if lvl_pres_qc not in args.depth_qc:
        return True
    if lvl_temp_qc not in args.temperature_qc:
        return True
    if lvl_psal_qc not in args.salinity_qc:
        return True
    ## must have a value for pressure, temperature and salinity (WOD can flag a missing measurement as accepted)
    if numpy.isnan(lvl_pres) or numpy.isnan(lvl_temp) or numpy.isnan(lvl_psal):
        return True
    ## add future per-level tests here
    return False

def read_levels(nc, name):
    # read a per-level variable as a numpy array of floats, with WOD's missing value turned into NaN
    values = numpy.array(nc.variables[name][:], dtype=float)
    values[values == WOD_MISSING] = numpy.nan
    return values

def read_level_flags(nc, name, n_levels):
    # read a per-level WOD flag variable as a list of ints (0 means accepted); dummy values if the file doesn't have it
    if name in nc.variables:
        return [int(x) for x in nc.variables[name][:]]
    return [DUMMY_QC] * n_levels

# argument setup: same arguments as argonc_input.py, so the two are interchangeable in a slurm script
def parse_list(s):
    return [int(x) for x in s.split(',')]

parser = argparse.ArgumentParser()
parser.add_argument("--year", type=int, help="Year to consider")
parser.add_argument("--month", type=int, help="Month to consider")
parser.add_argument("--temperature_qc", type=parse_list, default=[0], help="WOD per-level temperature flags to accept, like '0' or '0,1'. Default 0 (accepted).")
parser.add_argument("--salinity_qc", type=parse_list, default=[0], help="WOD per-level salinity flags to accept. Default 0 (accepted).")
parser.add_argument("--depth_qc", type=parse_list, default=[0], help="WOD per-level depth (z) flags to accept. Default 0 (accepted).")
parser.add_argument("--data_dir", type=str, help="directory with one month of single-cast WOD netCDF files")
parser.add_argument("--output_file", type=str, help="name of output file, with path.")
parser.add_argument("--append", action='store_true', help="if set and output_file already exists, keep the profiles in it from other data sources, and replace any from an earlier run of this script with the new ones.")
args = parser.parse_args()

source_dir = args.data_dir
# a data directory that doesn't exist is treated like a month with no profiles: say so loudly in the log, then carry on,
# so the output and rejects files are still written (with nothing from this script in them) and the rest of the pipeline isn't blocked.
if not os.path.isdir(source_dir):
    print(f'WARNING: data directory {source_dir} does not exist; treating it as a month with no profiles.')
filetype = 'wod_nc'    # same for every profile; --append also uses it to recognize rows from an earlier run of this script

julds = []
lats = []
lons = []
filetypes = []
temps = []
psals = []
pressures = []
temps_qc = []
psals_qc = []
pressures_qc = []
floats = []
cycles = []
flags = []

rejects = pandas.DataFrame(columns=['float', 'cycle', 'longitude', 'latitude', 'juld', 'flag'])

for fn in sorted(glob.glob(os.path.join(source_dir, '*.nc'))):
    print(fn)

    try:
        nc = netcdf_file(fn, 'r', mmap=False)
    except Exception as e:
        print(f'❌ Could not open {fn}: {e}')
        continue

    # extract variables
    cast_id = int(nc.variables['wod_unique_cast'].getValue())
    LATITUDE = float(nc.variables['lat'].getValue())
    LONGITUDE = float(nc.variables['lon'].getValue())
    date = WOD_EPOCH + datetime.timedelta(days=float(nc.variables['time'].getValue()))
    juld = helpers.datetime_to_datenum(date)
    cycle = str(cast_id)     # WOD casts have no cycle number; the WOD unique cast number keeps every row traceable to its file

    depth = read_levels(nc, 'z')
    temp = read_levels(nc, 'Temperature')
    has_salinity = 'Salinity' in nc.variables
    if has_salinity:
        psal = read_levels(nc, 'Salinity')
    else:
        psal = numpy.full(len(depth), numpy.nan)
    pres_qc = read_level_flags(nc, 'z_WODflag', len(depth))
    temp_qc = read_level_flags(nc, 'Temperature_WODflag', len(depth))
    psal_qc = read_level_flags(nc, 'Salinity_WODflag', len(depth))
    nc.close()

    # depth to pressure with TEOS-10. gsw wants height, which is negative below the sea surface, so flip the sign of depth.
    pres = gsw.p_from_z(-depth, LATITUDE)

    # the dataframe holds plain python lists, same as argonc_input.py
    pres = pres.tolist()
    temp = temp.tolist()
    psal = psal.tolist()

    # per-profile tests
    flag = profile_flag(has_salinity)

    # filter off bad levels
    levels = list(zip(pres, pres_qc, temp, temp_qc, psal, psal_qc))
    levels = [lvl for lvl in levels if not level_is_bad(*lvl, args)]
    ## a profile with no levels left is rejected too. Only flag this for profiles that were fine up to here,
    ## so flag 2 always means 'level filtering emptied an otherwise acceptable profile'.
    if flag == 0 and len(levels) == 0:
        flag += 2

    # drop lousy profiles: if any flag is set, reject the profile
    if flag > 0:
        rejects.loc[len(rejects)] = {
            'float': DUMMY_FLOAT,
            'cycle': cycle,
            'longitude': LONGITUDE,
            'latitude': LATITUDE,
            'juld': juld,
            'flag': flag
        }
        continue

    pres = [lvl[0] for lvl in levels]
    temp = [lvl[2] for lvl in levels]
    psal = [lvl[4] for lvl in levels]
    pres_qc = [lvl[1] for lvl in levels]
    temp_qc = [lvl[3] for lvl in levels]
    psal_qc = [lvl[5] for lvl in levels]

    # append to dataframe
    julds.append(juld)
    lats.append(LATITUDE)
    lons.append(LONGITUDE)
    filetypes.append(filetype)
    temps.append(temp)
    psals.append(psal)
    pressures.append(pres)
    temps_qc.append(temp_qc)
    psals_qc.append(psal_qc)
    pressures_qc.append(pres_qc)
    floats.append(DUMMY_FLOAT)
    cycles.append(cycle)
    flags.append(flag)

df = pandas.DataFrame({
    'float': floats,
    'cycle': cycles,
    'juld': julds,
    'longitude': lons,
    'latitude': lats,
    'temperature': temps,
    'temperature_qc': temps_qc,
    'salinity': psals,
    'salinity_qc': psals_qc,
    'pressure': pressures,
    'pressure_qc': pressures_qc,
    'filetype': filetypes,
    'flag': flags
})

# rejects go right beside the output file: <output file name without .parquet>_wod_rejects.parquet
# rejects are never appended: each input script writes its own rejects file, tagged with its data source so they don't overwrite each other
rejects.to_parquet(os.path.splitext(args.output_file)[0] + '_wod_rejects.parquet', engine='pyarrow')
helpers.write_profiles_parquet(df, args.output_file, args.append, filetype)
