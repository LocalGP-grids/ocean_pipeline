## data selection flags
# 1: position QC unacceptable
# 2: timestamp QC unacceptable
# 4: startup cycle
# 8: bad apex float
# 16: pressure out of order
# 32: no realtime data allowed
# 64: delayed mode only for older data

import glob, os, sys, pandas, xarray, argparse, numpy, datetime
from helpers import helpers

# argument setup
def parse_list(s):
    return [int(x) for x in s.split(',')]

parser = argparse.ArgumentParser()
parser.add_argument("--year", type=int, help="Year to consider")
parser.add_argument("--month", type=int, help="Month to consider")
parser.add_argument("--temperature_qc", type=parse_list, help="temperature QC flags to accept")
parser.add_argument("--salinity_qc", type=parse_list, help="salinity QC flags to accept")
parser.add_argument("--pressure_qc", type=parse_list, help="pressure QC flags to accept")
parser.add_argument("--data_dir", type=str, help="directory with Argovis JSON")
parser.add_argument("--output_file", type=str, help="name of output file, with path.")
parser.add_argument("--append", action='store_true', help="if set and output_file already exists, keep the profiles in it from other data sources, and replace any from an earlier run of this script with the new ones.")
args = parser.parse_args()

year = args.year
month = f'{args.month:02d}'

source_dir = args.data_dir
# a data directory that doesn't exist is treated like a month with no profiles: say so loudly in the log, then carry on,
# so the output and rejects files are still written (with nothing from this script in them) and the rest of the pipeline isn't blocked.
if not os.path.isdir(source_dir):
    print(f'WARNING: data directory {source_dir} does not exist; treating it as a month with no profiles.')
filetype = 'argo_nc_https://www.seanoe.org/data/00311/42182#116315/'    # same for every profile; --append also uses it to recognize rows from an earlier run of this script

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

for fn in glob.glob(os.path.join(source_dir, '*.nc')):
    print(fn)

    #xar = xarray.open_dataset(fn)
    xar = helpers.safe_open_dataset(fn)

    # extract variables
    N_PARAM = xar.sizes['N_PARAM']
    if N_PARAM < 3:
        print('nparam')
        continue
    JULD = xar['JULD'].to_dict()['data'][0]
    JULD_QC = xar['JULD_QC'].to_dict()['data'][0]
    JULD_QC = int(JULD_QC) if type(JULD_QC) is bytes else None
    LONGITUDE = xar['LONGITUDE'].to_dict()['data'][0]
    LATITUDE = xar['LATITUDE'].to_dict()['data'][0]
    POSITION_QC = xar['POSITION_QC'].to_dict()['data'][0]
    POSITION_QC = int(POSITION_QC) if type(POSITION_QC) is bytes else None
    PLATFORM_NUMBER = int(xar['PLATFORM_NUMBER'].to_dict()['data'][0])
    CYCLE_NUMBER = int(xar['CYCLE_NUMBER'].to_dict()['data'][0])
    DIRECTION = xar['DIRECTION'].to_dict()['data'][0].decode('UTF-8')
    cycle = str(CYCLE_NUMBER).zfill(3)
    if DIRECTION == 'D':
        cycle += 'D'
    DATA_MODE = xar['DATA_MODE'].to_dict()['data'][0].decode('UTF-8')
    presvar = 'PRES'
    tempvar = 'TEMP'
    psalvar = 'PSAL'
    if DATA_MODE in ['A', 'D']:
        presvar = 'PRES_ADJUSTED'
        tempvar = 'TEMP_ADJUSTED'
        psalvar = 'PSAL_ADJUSTED'
    pres = xar[presvar].to_dict()['data'][0]
    temp = xar[tempvar].to_dict()['data'][0]
    psal = xar[psalvar].to_dict()['data'][0]
    pres_qc = [int(qc) if type(qc) is bytes else None for qc in xar[presvar+'_QC'].to_dict()['data'][0]]
    temp_qc = [int(qc) if type(qc) is bytes else None for qc in xar[tempvar+'_QC'].to_dict()['data'][0]]
    psal_qc = [int(qc) if type(qc) is bytes else None for qc in xar[psalvar+'_QC'].to_dict()['data'][0]]
    PRES_ADJUSTED_ERROR = xar['PRES_ADJUSTED_ERROR'].to_dict()['data'][0]

    # drop lousy profiles
    flag = 0
    ## QC 1 position
    if POSITION_QC not in [1,2]:
        flag += 1
    ## QC 1 time
    #if JULD_QC not in [1,2,8]:
    if JULD_QC not in [1,2]: # OP20260901: try removing 8 to re-examine tail biases
        flag += 2
    ## no startup cycles
    if CYCLE_NUMBER == 0:
        flag += 4
    ## bad APEX floats
    if 20 in PRES_ADJUSTED_ERROR:
        flag += 8
    ## pressure out of order, more than 2.4dbar
    if any(x[0] - x[1] > 2.4 for x in zip(pres, pres[1:])):
        flag += 16
    ## no realtime variables ever
    #if DATA_MODE == 'R':
    #    flag += 32
    # delayed mode only 5+ years in the past
    #if JULD < datetime.datetime(2021,1,1) and DATA_MODE != 'D':
    #    flag += 64
    ## if any of these are true, reject the profile
    if flag > 0:
        rejects.loc[len(rejects)] = {
            'float': PLATFORM_NUMBER,
            'cycle': cycle,
            'longitude': LONGITUDE,
            'latitude': LATITUDE,
            'juld': helpers.datetime_to_datenum(JULD),
            'flag': flag
        }
        continue

    # filter off bad levels
    levels = list(zip(pres, pres_qc, temp, temp_qc, psal, psal_qc))
    dump_levels = []
    for i, level in enumerate(levels):
        lvl_pres, lvl_pres_qc, lvl_temp, lvl_temp_qc, lvl_psal, lvl_psal_qc = level
        ## must have pressure and temperature
        if lvl_pres in [None, numpy.nan] or lvl_temp in [None, numpy.nan]:
            dump_levels.append(i)
        ## must have acceptable QC for all measurements
        if lvl_pres_qc not in args.pressure_qc or lvl_temp_qc not in args.temperature_qc or lvl_psal_qc not in args.salinity_qc:
            dump_levels.append(i)
        ## no negative pressures
        if lvl_pres<0:
            dump_levels.append(i)
    levels = [lvl for i, lvl in enumerate(levels) if i not in dump_levels]
    pres = [lvl[0] for lvl in levels]
    temp = [lvl[2] for lvl in levels]
    psal = [lvl[4] for lvl in levels]
    pres_qc = [lvl[1] for lvl in levels]
    temp_qc = [lvl[3] for lvl in levels]
    psal_qc = [lvl[5] for lvl in levels]

    # append to dataframe
    julds.append(helpers.datetime_to_datenum(JULD))
    lats.append(LATITUDE)
    lons.append(LONGITUDE)
    filetypes.append(filetype)
    temps.append(temp)
    psals.append(psal)
    pressures.append(pres)
    temps_qc.append(temp_qc)
    psals_qc.append(psal_qc)
    pressures_qc.append(pres_qc)
    floats.append(PLATFORM_NUMBER)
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

# rejects go right beside the output file: <output file name without .parquet>_argo_rejects.parquet
# rejects are never appended: each input script writes its own rejects file, tagged with its data source so they don't overwrite each other
rejects.to_parquet(os.path.splitext(args.output_file)[0] + '_argo_rejects.parquet', engine='pyarrow')
helpers.write_profiles_parquet(df, args.output_file, args.append, filetype)
