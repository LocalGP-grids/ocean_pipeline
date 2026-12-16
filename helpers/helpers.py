## warning flags applied during interpolation and / or integration
# 1: degenerate levels have been dropped
# 2: pressure was found to be monotonically decreasing; was reversed
# 4: a variable of interest had NaNs / Nones
# 8: pressure was found to be non-monartonic, was sorted
# 16: insufficient data to interpolate over
# 32: pressure had NaNs / Nones
# 64: couldn't extrapolate to bounds of desired range
# 128: interpolated levels were masked for being too far from a neighbor
# 256: unimplemented codepath
# 512: mld estimator failed
# 1024: dynamic height anomaly estimator failed
# 2048: ECCO steric height anomaly estimator failed
# 4096: ECCO thermosteric_hgt_anom_linear estimator failed
# 8192: ECCO halosteric_hgt_anom_linear estimator failed
# 16384: ECCO thermosteric_hgt_anom estimator failed
# 32768: ECCO halosteric_hgt_anom estimator failed

import numpy, datetime, scipy.interpolate, scipy.integrate, math, operator, juliandate, bisect, warnings, xarray, gsw, os, pandas

def mljul(year, month, day, time):
    # compute something appropriate to interpret as matlab's julian day

    julian = juliandate.from_gregorian(year, month, day)
    if time is None or numpy.isnan(julian):
        return julian
    else:
        return julian + time/24

def datenum_to_datetime(dn):
    # MATLAB datenum: days since Jan 0, 0000
    return datetime.datetime.fromordinal(int(dn)) + \
           datetime.timedelta(days=dn % 1) - \
           datetime.timedelta(days=366)

def datetime_to_datenum(dt):
    matlab_epoch = datetime.datetime(1, 1, 1)  # Python datetime has no year 0
    delta = dt - matlab_epoch
    return delta.days + delta.seconds / 86400 + 366 + 1

def remap_longitude(longitude):
    # map longitudes onto [20,380)

    while longitude < 20:
        longitude += 360
    while longitude >= 380:
        longitude -= 360
    return longitude

def find_bracket(lst, low_roi, high_roi):
    # lst: ordered list of floats
    # low_roi: lower bound of region of interest
    # high_roi: upper bound "
    # returns the indexes of the last element below and first element above the ROI, without running off ends of list

    if low_roi <= lst[0]:
        low_index = 0
    else:
        low = 0
        high = len(lst) - 1
        low_index = -1

        while low <= high:
            mid = (low + high) // 2

            if lst[mid] < low_roi:
                low_index = mid
                low = mid + 1
            else:
                high = mid - 1

    if high_roi >= lst[-1]:
        high_index = len(lst) - 1
    else:
        low = 0
        high = len(lst) - 1
        high_index = -1

        while low <= high:
            mid = (low + high) // 2

            if lst[mid] > high_roi:
                high_index = mid
                high = mid - 1
            else:
                low = mid + 1

    return low_index, high_index

def pad_bracket(lst, low_roi, high_roi, buffer, places):
    # returns the indexes of the last element below and first element above an ROI padded with <buffer>, and containing at least <places> elements in the padding.

    tight_bracket = find_bracket(lst, low_roi, high_roi)
    buffer_bracket = find_bracket(lst, low_roi - buffer, high_roi + buffer)

    low = buffer_bracket[0]
    if tight_bracket[0] - buffer_bracket[0] < places-1: # -1 since find_bracket gives the first bound in the wing, so there's already one point in the wing even for tight_bracket
        low = max(0, tight_bracket[0] - places+1)

    high = buffer_bracket[1]
    if buffer_bracket[1] - tight_bracket[1] < places-1:
        high = min(len(lst)-1, tight_bracket[1] + places-1)

    return low, high

def tidy_profile(pressure, var, flag):
    # pchip needs pressures to be monotonically increasing; WOD needs some tidying in this regard.
    # also need the dependent variable to always be defined

    ## dependent variable must be defined
    mask = [0]*len(var)
    for i in range(len(var)):
        if var[i] is None or not numpy.isfinite(var[i]):
            mask[i] = 1
            flag = flag | 4
    p = [pressure[i] for i in range(len(mask)) if mask[i]==0]
    v = [var[i] for i in range(len(mask)) if mask[i]==0]

    ## pressure must be defined
    mask = [0]*len(p)
    for i in range(len(p)):
        if p[i] is None or math.isnan(p[i]):
            mask[i] = 1
            flag = flag | 32
    p = [p[i] for i in range(len(mask)) if mask[i]==0]
    v = [v[i] for i in range(len(mask)) if mask[i]==0]

    ## drop degenerate levels and flag
    mask = [0]*len(p)
    for i in range(len(p)-1):
        if p[i] == p[i+1]:
            mask[i] = 1
            mask[i+1] = 1
            flag = flag | 1
    p = [p[i] for i in range(len(mask)) if mask[i]==0]
    v = [v[i] for i in range(len(mask)) if mask[i]==0]

    if all(p[i] < p[i + 1] for i in range(len(p) - 1)):
        # pressure is monotonically increasing, return
        return p, v, flag

    if all(p[i] > p[i + 1] for i in range(len(p) - 1)):
        # pressure is monotonically decreasing, reverse and return
        flag = flag | 2
        return p[::-1], v[::-1], flag

    # pressure is non-monotonic, sort and try again
    x = sorted(zip(p,v))
    p = [element[0] for element in x]
    v = [element[1] for element in x]
    flag = flag | 8
    return tidy_profile(p,v,flag)


def interpolate_to_levels(row, var, levels, pressure_buffer=-1, pressure_index_buffer=5):
    # interpolate <var> to <levels> using PCHIP interpolation
    # keep <pressure_buffer> dbar on either side of the ROI and <pressure_index_buffer> points in the pressure buffer margins, at least,
    #    unless pressure_buffer < 0, in which case just keep the whole profile.

    pressure, variable, flag = tidy_profile(row['pressure'], row[var], row['flag'])

    # some truly pathological profiles will have no levels left at this point
    if len(pressure) == 0:
        interp = numpy.full(len(levels), numpy.nan)
        flag = flag | 16
        return interp, flag

    # find indexes of ROI
    p_bracket = [0, len(pressure)]
    if pressure_buffer > 0:
        p_bracket = pad_bracket(pressure, levels[0], levels[-1], pressure_buffer, pressure_index_buffer)

    # ROI must contain at least two points for Pchip
    if len(pressure[p_bracket[0]:p_bracket[1]+1]) < 2:
        interp = numpy.full(len(levels), numpy.nan)
        flag = flag | 16
        return interp, flag
    else:
        # interpolate; don't extrapolate to levels outside of measurement range
        interp = scipy.interpolate.PchipInterpolator(pressure[p_bracket[0]:p_bracket[1]+1], variable[p_bracket[0]:p_bracket[1]+1], extrapolate=False)(levels)

        # flag prevented extrapolation
        if levels[0] < pressure[0] or levels[-1] > pressure[-1]:
            flag = flag | 64

        # if there wasn't a measured level within a certain radius of each level of interest, mask the interpolation at that level.
        interp, f = mask_far_interps(pressure[p_bracket[0]:p_bracket[1]+1], levels, interp)
        flag = flag | f

        return interp, flag

def filterQCandPressure(t,s,p, t_qc,s_qc,p_qc, pressure_qc, temperature_qc, salinity_qc, pressure):
    # keep only levels where p, t and psal have qc flags found in <pressure_qc>, <temperature_qc>, and <salinity_qc> respectively, and pressure is below <pressure>.
    data = list(zip(t,s,p,t_qc,s_qc,p_qc))
    goodTPS = list(filter(lambda level: level[3] in temperature_qc and level[4] in salinity_qc and level[5] in pressure_qc and level[2]<pressure, data))
    t_filter = [x[0] for x in goodTPS]
    p_filter = [x[2] for x in goodTPS]
    s_filter = [x[1] for x in goodTPS]
    tqc_filter = [x[3] for x in goodTPS]
    pqc_filter = [x[5] for x in goodTPS]
    sqc_filter = [x[4] for x in goodTPS]

    return t_filter, s_filter, p_filter, tqc_filter, sqc_filter, pqc_filter

def mask_far_interps(measured_pressures, interp_levels, interp_values):
    # mask interpolated values that are too far from the nearest measured pressure

    flag = 0
    for i, level in enumerate(interp_levels):
        ## determine how far is too far:
        radius = 0
        if level < 50:
            radius = 50
        elif level < 150:
            radius = 150
        else:
            radius = 200

        i_below = 0
        i_above = len(measured_pressures)-1
        for j in range(len(measured_pressures)):
            if measured_pressures[j] <= level:
                i_below = j
            else:
                i_above = j
                break
        if abs(measured_pressures[i_below] - level) > radius or abs(measured_pressures[i_above] - level) > radius:
            interp_values[i] = numpy.nan
            flag = 128


    return interp_values, flag

def trapezoidal_integration(row, var, pressure_range, interpolate_spacing=0.2):
    # perform a trapezoidal integral of the 1D float vector row[var] with pressure on the x axis,
    # from pressure_range[0] to pressure_range[1].
    # if interpolate_spacing > 0, will pchip interpolate to a comb before integration
    # note that not interpolating may result in pressure_range not falling on extant values,
    # in which case the integration region will be narrower than the requested range.

    flag = 0

    if interpolate_spacing > 0:
        levels = integration_comb(pressure_range, interpolate_spacing)
        interp_var, f = interpolate_to_levels(row, var, levels)
        flag = flag | f
        return [scipy.integrate.trapezoid(interp_var, x=levels)], flag
    else:
        low_i = -1
        high_i = -1
        for i, lvl in enumerate(row['pressure']):
            if lvl<=pressure_range[0]:
                low_i = i
            elif lvl<=pressure_range[1]:
                high_i = i
        if row['pressure'][low_i] < pressure_range[0]:
            low_i += 1 # force bounds to be inside pressure range if they fall outside
        if low_i == -1 or high_i == -1 or low_i >= high_i:
            return [None], flag | 64 # bit of a stretch of this flag but hopefully context will clarify
        else:
            return [scipy.integrate.trapezoid(row[var][low_i:high_i+1], x=row['pressure'][low_i:high_i+1])], flag

def integration_comb(region, spacing=0.2):
    # generates a level spectrum with <spacing> levels populating the <region>

    pressure = []
    low_roi, high_roi = region
    pressure.extend(numpy.arange(low_roi, high_roi+spacing, spacing))

    return numpy.round(pressure, 6)

def dz_integration(row, var):
    return [None], 256 # unimplemented

def choose_profile(group, take_first=False):
    # prefer the highest resolution profile as calculated over the depth range covered by all profiles in the group
    # allow a slightly lower res profile if it goes deeper

    if take_first:
        return group.iloc[0]

    df = group.copy()
    shallowest = df['pressure'].apply(lambda lst: lst[-1]).min() # ie shallowest bottom of all the profiles in the group
    df['resolution'] = df['pressure'].apply(lambda lst: len(lst[:bisect.bisect_right(lst, shallowest)])/shallowest)

    # find best resolution
    highest_res_idx = 0
    for i in range(len(group)):
        if df.iloc[i]['resolution'] > df.iloc[highest_res_idx]['resolution']:
            highest_res_idx = i

    # see if any profiles are almost as high res but go deeper
    preferred = highest_res_idx
    for i in range(len(group)):
        if df.iloc[i]['resolution']*1.15 >= df.iloc[highest_res_idx]['resolution'] and df.iloc[i]['pressure'][-1] >= df.iloc[preferred]['pressure'][-1]:
            preferred = i

    return group.iloc[preferred]

def merge_qc(qc_lists):
    if len(qc_lists[0]) > 0:
        return [max(column) for column in zip(*qc_lists)]
    else:
        return []

def mld_estimator(row, errorflag=512):
    # estimate the mixed layer depth for this profile
    # row['potential_density'] == gsw potential density from which to estimate MLD threshold

    reference_depth = 10
    reference_density, f = interpolate_to_levels(row, 'potential_density', [reference_depth])
    if numpy.isnan(reference_density[0]):
        return [None], f
    threshold_density = reference_density[0] + 0.03

    # inverse pchip interp
    pressure, potential_density, flag = tidy_profile(row['pressure'], row['potential_density'], row['flag'])
    # some truly pathological profiles will have no levels left at this point
    if len(pressure) == 0:
        flag = flag | 16
        return [None], flag
    # ROI must contain at least two points for Pchip
    if len(pressure) < 2:
        flag = flag | 16
        return [None], flag

    pchip = scipy.interpolate.PchipInterpolator(pressure, potential_density, extrapolate=False)
    roots = numpy.asarray(pchip.solve(threshold_density, extrapolate=False), dtype=float)

    # it's on you to make sure you're giving it a search range without a zillion roots
    if len(roots) > 0 and not numpy.isnan(roots[0]):
        # return the first root > reference pressure
        roots.sort()
        for r in roots:
            if r > reference_depth:
                return [r], flag
        return [None], errorflag # roots exist but none of them physical
    else:
        return [None], errorflag

def dha(row, pressure_range, errorflag=1024):
    # calculate the dynamic height anomaly for this profile,
    # integrated from pressure_range[0] to the reference pressure pressure_range[1]
    # row must have absolute_salinity, conservative_temperature and pressure all available.

    flag = 0

    # create a dense comb for integration
    # we use our interpolation and not the gsw built-in interpolation as we impose some panics if we aren't satisfied with the in-situ data
    pressure_comb = integration_comb(pressure_range, spacing=0.2)
    SA_comb, f = interpolate_to_levels(row, 'absolute_salinity', pressure_comb)
    flag = flag | f
    CT_comb, f = interpolate_to_levels(row, 'conservative_temperature', pressure_comb)
    flag = flag | f
    if any(x is None or numpy.isnan(x) for x in SA_comb) or any(x is None or numpy.isnan(x) for x in CT_comb) or any(x is None or numpy.isnan(x) for x in pressure_comb):
        return [None], flag
    dynamic_height_anom = gsw.geostrophy.geo_strf_dyn_height(SA_comb, CT_comb, pressure_comb, p_ref=pressure_range[1])[0] #ie we want the integral from the start of the pressure range, which corresponds to the first pressure in the comb
    # give me a number or give me None
    if math.isnan(dynamic_height_anom):
        return [None], errorflag
    else:
        return [dynamic_height_anom], 0


def pchip_search(target, init_min, init_max, init_step, row, variable):
    threshold = 0.0001
    guess = -99999
    fguess = -99999
    range_min = max(init_min, min(row['pressure']))
    range_max = min(init_max, max(row['pressure']))
    comb = numpy.arange(range_min, range_max + init_step, init_step)
    iterations = 0

    while abs(fguess - target) > threshold and iterations < 100 and range_max > range_min:
        fcomb, flag = interpolate_to_levels(row, variable, comb)
        lower = None
        upper = None
        # find the first bracket around the target value
        for i in range(len(fcomb)-1):
            if fcomb[i] <= target and fcomb[i+1] > target:
                lower = i
                upper = i+1
                break
        if lower is None:
            return None # nothing brackets the target value, give up
        guess = comb[lower]
        fguess = fcomb[lower]
        range_min = comb[lower]
        range_max = comb[upper]
        if range_max == range_min:
            break
        stepsize = (range_max - range_min) / 10
        comb = numpy.arange(range_min, range_max + stepsize, stepsize)
        iterations += 1

    if abs(fguess - target) < threshold:
        return guess
    else:
        return None

def safe_open_dataset(fn):
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always", RuntimeWarning)
        try:
            xar = xarray.open_dataset(fn)
        except Exception as e:
            print(f"❌ Could not open {fn}: {e}")
            return None

        for warning in w:
            if "invalid value encountered in cast" in str(warning.message):
                # happens once in a while, seems like an automatic time conversion choke
                date = xar['JULD'].to_dict()['data'][0]
                juldqc = int(xar['JULD_QC'].to_dict()['data'][0])
                refdate = xar['REFERENCE_DATE_TIME'].to_dict()['data']
                print(f"⚠️ Time cast warning in: {fn}; JULD: {str(date)}, JULD_QC: {juldqc}, REFERENCE_DATE_TIME: {refdate}")

        return xar

def write_profiles_parquet(df, output_file, append, filetype):
    # write the dataframe of selected profiles made by an input script (argonc_input.py, wodnc_input.py...) to <output_file>.
    # filetype is the value that input script puts in the 'filetype' column of every row it makes.
    # append False: write df as <output_file>, replacing any file already there.
    # append True: if <output_file> doesn't exist, create it. If it does exist:
    #   1. throw away the rows already in it that have this same filetype (left over from an earlier run of the same input script),
    #   2. keep the rows with any other filetype (they came from other data sources),
    #   3. add the rows of df after them.
    # So running the same input script again (say, after slurm requeues the job) replaces its rows instead of doubling them.
    # The price: two different batches with the same filetype can't share a file; the second replaces the first.

    if append and os.path.exists(output_file):
        existing = pandas.read_parquet(output_file, engine='pyarrow')
        # refuse to mix files with different columns, rather than quietly filling the gaps with NaN
        if list(existing.columns) != list(df.columns):
            raise ValueError(f'cannot append to {output_file}: it has columns {list(existing.columns)}, but the new data has {list(df.columns)}')
        other_sources = existing[existing['filetype'] != filetype]
        print(f'appending to {output_file}: replacing {len(existing) - len(other_sources)} old rows of filetype {filetype} with {len(df)} new ones, keeping {len(other_sources)} rows from other sources')
        if len(df) == 0:
            df = other_sources.reset_index(drop=True)
        elif len(other_sources) > 0:
            df = pandas.concat([other_sources, df], ignore_index=True)

    # write to a temporary file and then rename it over the real one,
    # so a job killed mid-write can't leave a half-written parquet file where the profiles already collected used to be.
    temp_file = output_file + '.tmp'
    df.to_parquet(temp_file, engine='pyarrow')
    os.replace(temp_file, output_file)

def ecco_steric_estimators(estimator, row, pressure_range, integration_mode, ecco_stationary=False):
    # ECCO steric height estimators following https://ecco-v4-python-tutorial.readthedocs.io/Steric_height.html
    # estimator: 'steric_hgt_anom', 'thermosteric_hgt_anom_linear', 'halosteric_hgt_anom_linear', 'thermosteric_hgt_anom', 'halosteric_hgt_anom'
    # pressure_range: [min, max] pressure in dbar to integrate over for integration_mode=='trapezoidal'
    # integration_mode: 'trapezoidal' only (other modes forthcoming).
    # ecco_stationary: calculate and return the specific volume estimator exactly as ecco for the sake of unit testing

    flag = 0
    errorflag = {
        'steric_hgt_anom': 2048, 
        'thermosteric_hgt_anom_linear': 4096, 
        'halosteric_hgt_anom_linear': 8192, 
        'thermosteric_hgt_anom': 16384, 
        'halosteric_hgt_anom': 32768
    }[estimator]

    # constants
    S_Ar = 35.16504
    T_Cr = 0.
    g = 9.81

    # physical varibles
    if not 'absolute_salinity' in row:
        row['absolute_salinity'] = gsw.conversions.SA_from_SP(row['salinity'], row['pressure'], row['longitude'], row['latitude'])
    if not 'conservative_temperature' in row:
        row['conservative_temperature'] = gsw.conversions.CT_from_t(row['absolute_salinity'], row['temperature'], row['pressure'])

    # preinterpolation
    if ecco_stationary:
        absolute_salinity = numpy.array(row['absolute_salinity'])
        conservative_temperature = numpy.array(row['conservative_temperature'])
        levels = numpy.array(row['pressure'])
    else:
        combspace = 0.2
        levels = integration_comb(pressure_range, spacing=0.2)
        absolute_salinity, f = interpolate_to_levels(row, 'absolute_salinity', levels)
        flag = flag | f
        if estimator not in ['halosteric_hgt_anom_linear', 'halosteric_hgt_anom']:
            conservative_temperature, f = interpolate_to_levels(row, 'conservative_temperature', levels)
            flag = flag | f

    # compute the specific volume estimator to be integrated
    specvol_standard = gsw.density.specvol(S_Ar,T_Cr,levels)
    if estimator == 'steric_hgt_anom':
        dens = gsw.density.rho(absolute_salinity, conservative_temperature, levels)
        specvol_est = 1/dens - specvol_standard
    elif estimator == 'thermosteric_hgt_anom_linear':
        alpha = gsw.density.alpha(S_Ar,T_Cr,levels)
        specvol_est = specvol_standard*alpha*(conservative_temperature - T_Cr)
    elif estimator == 'halosteric_hgt_anom_linear':
        beta = gsw.density.beta(S_Ar,T_Cr,levels)
        specvol_est = -specvol_standard*beta*(absolute_salinity - S_Ar)
    elif estimator == 'thermosteric_hgt_anom':
        specvol_est = gsw.density.specvol(S_Ar,conservative_temperature,levels) - specvol_standard
    elif estimator == 'halosteric_hgt_anom':
        specvol_est = gsw.density.specvol(absolute_salinity,T_Cr,levels) - specvol_standard

    if ecco_stationary:
        return specvol_est

    # integrate
    if integration_mode == 'trapezoidal':
        levels = numpy.array([10000*x for x in levels]) # must integrate in Pa
        steric_hgt_anom_est = scipy.integrate.trapezoid(specvol_est/g, x=levels)
    else:
        return [None], flag | 256 # unimplemented

    # give me a number or give me None
    if math.isnan(steric_hgt_anom_est):
        return [None], flag | errorflag
    else:
        return [steric_hgt_anom_est], flag
