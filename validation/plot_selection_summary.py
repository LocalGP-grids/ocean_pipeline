# Summary plots of the profile selection step (argonc_input.py + wodnc_input.py) over a whole run.
# usage: python plot_selection_summary.py --data_dir <run output dir> [--output_dir <dir>] [--runtag <tag>] [--cell_size 1] [--no_coastlines]
#
# data_dir is the folder the pipeline wrote its parquet files to; it is searched including all its subfolders (the YYYY_MM folders),
# for the three files the selection step leaves for each month:
#   <runtag>_<year>_<month>_selected_profiles.parquet                 profiles selected, Argo and WOD together
#   <runtag>_<year>_<month>_selected_profiles_argo_rejects.parquet    Argo profiles rejected
#   <runtag>_<year>_<month>_selected_profiles_wod_rejects.parquet     WOD profiles rejected
# Other parquet files in there (variable creation, downsampling and their rejects) are ignored.
#
# The selected profiles are split by data source using their 'filetype' column (it starts with 'argo' or 'wod'),
# giving four categories: selected Argo, selected WOD, rejected Argo, rejected WOD.
#
# Five plots are saved to output_dir, which is the folder you ran the script from unless you say otherwise:
#   selection_counts_timeseries.png   number of profiles per month, one panel per category
#   selection_map_argo_selected.png   where the selected Argo profiles are, all months added together
#   selection_map_wod_selected.png    same for selected WOD profiles
#   selection_map_argo_rejects.png    same for rejected Argo profiles
#   selection_map_wod_rejects.png     same for rejected WOD profiles
# The maps show the number of profiles in each <cell_size> degree cell, on a log color scale.
#
# Coastlines are drawn with cartopy if it is installed. The first time cartopy draws coastlines it downloads a small file;
# on a machine with no internet access, or without cartopy, use --no_coastlines.

import argparse, datetime, glob, os, re, sys
import numpy, pandas
import matplotlib
matplotlib.use('Agg')    # draw straight to files; no screen needed, so this works inside a slurm job
import matplotlib.pyplot as plt
import matplotlib.colors, matplotlib.dates, matplotlib.ticker

# the three kinds of parquet file the selection step writes, by the end of their file names
FILE_SUFFIXES = {
    'selected':     '_selected_profiles.parquet',
    'argo_rejects': '_selected_profiles_argo_rejects.parquet',
    'wod_rejects':  '_selected_profiles_wod_rejects.parquet',
}

ARGO_COLOR = '#257de0'
WOD_COLOR = '#f47230'

# the four categories of profile.
#   name: used in the names of the plot files
#   file: which kind of parquet file its profiles are in
#   source: None to count every row in that file, or 'argo' / 'wod' to count only rows whose filetype starts with that
#   color: line color in the timeseries; one color per data source
CATEGORIES = [
    {'name': 'argo_selected', 'file': 'selected',     'source': 'argo', 'title': 'Selected Argo profiles', 'color': ARGO_COLOR},
    {'name': 'wod_selected',  'file': 'selected',     'source': 'wod',  'title': 'Selected WOD profiles',  'color': WOD_COLOR},
    {'name': 'argo_rejects',  'file': 'argo_rejects', 'source': None,   'title': 'Rejected Argo profiles', 'color': ARGO_COLOR},
    {'name': 'wod_rejects',   'file': 'wod_rejects',  'source': None,   'title': 'Rejected WOD profiles',  'color': WOD_COLOR},
]

# file names look like <runtag>_<year>_<month>_selected_profiles<nothing, or _argo_rejects, or _wod_rejects>.parquet
FILENAME_PATTERN = re.compile(r'^(.+)_(\d{4})_(\d{1,2})(_selected_profiles(?:_argo_rejects|_wod_rejects)?\.parquet)$')

# plot styling
TEXT_COLOR = '#191919'
QUIET_COLOR = '#666666'      # axis labels and tick labels
GRID_COLOR = '#e4e4e4'
COAST_COLOR = '#8a8a8a'
# one hue, light (few profiles) to dark (many profiles)
DENSITY_COLORS = ['#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e']

parser = argparse.ArgumentParser()
parser.add_argument("--data_dir", type=str, required=True, help="run output directory; searched with all its subfolders for the selection step's parquet files")
parser.add_argument("--output_dir", type=str, default='.', help="where to save the plots; default is the folder the script is run from")
parser.add_argument("--runtag", type=str, default=None, help="only use files from this run; needed only if data_dir holds more than one run")
parser.add_argument("--cell_size", type=float, default=1.0, help="size of the map cells, in degrees; default 1")
parser.add_argument("--no_coastlines", action='store_true', help="don't draw coastlines on the maps (no cartopy needed)")
args = parser.parse_args()

# ---------- find the files ----------

# first list every selection file there is, and which run each belongs to
files_found = []        # one entry per file: (runtag, year, month, end of file name, path)
runtags_found = set()
for filepath in sorted(glob.glob(os.path.join(args.data_dir, '**', '*_selected_profiles*.parquet'), recursive=True)):
    match = FILENAME_PATTERN.match(os.path.basename(filepath))
    if match is None:
        continue
    runtag, year, month, suffix = match.group(1), int(match.group(2)), int(match.group(3)), match.group(4)
    if args.runtag is not None and runtag != args.runtag:
        continue
    files_found.append((runtag, year, month, suffix, filepath))
    runtags_found.add(runtag)

if len(runtags_found) == 0:
    sys.exit(f'no selection files found under {args.data_dir}; nothing to plot.')
if len(runtags_found) > 1:
    sys.exit(f'found files from more than one run under {args.data_dir}: {sorted(runtags_found)}. Pick one with --runtag.')
runtag = list(runtags_found)[0]

# then file them by kind and month: files[kind of file][(year, month)] = path to that month's parquet file
files = {}
for kind in FILE_SUFFIXES:
    files[kind] = {}
for (runtag_of_file, year, month, suffix, filepath) in files_found:
    for kind in FILE_SUFFIXES:
        if suffix == FILE_SUFFIXES[kind]:
            if (year, month) in files[kind]:
                sys.exit(f"two {kind} files for {year}-{month:02d}: {files[kind][(year, month)]} and {filepath}. Not sure which to count; stopping.")
            files[kind][(year, month)] = filepath

# every month from the first one found to the last one found, as (year, month)
months_found = set()
for kind in FILE_SUFFIXES:
    months_found.update(files[kind].keys())
first_year, first_month = min(months_found)
last_year, last_month = max(months_found)
all_months = []
year, month = first_year, first_month
while (year, month) <= (last_year, last_month):
    all_months.append((year, month))
    month += 1
    if month == 13:
        year += 1
        month = 1
span_label = f'{first_year}-{first_month:02d} to {last_year}-{last_month:02d}'
print(f'run {runtag}: {span_label}, {len(all_months)} months')

# ---------- count profiles ----------

# map grid: cell edges in longitude and latitude
lon_edges = numpy.arange(-180, 180 + args.cell_size / 2, args.cell_size)
lat_edges = numpy.arange(-90, 90 + args.cell_size / 2, args.cell_size)

monthly_counts = {}     # monthly_counts[category name] = one number per month in all_months; NaN where the file is missing
map_counts = {}         # map_counts[category name] = 2D array, number of profiles in each map cell, [latitude, longitude]
no_position = {}        # no_position[category name] = number of profiles that can't go on the map (no usable longitude / latitude)

for category in CATEGORIES:
    name = category['name']
    monthly_counts[name] = []
    map_counts[name] = numpy.zeros((len(lat_edges) - 1, len(lon_edges) - 1))
    no_position[name] = 0

    kind = category['file']
    for (year, month) in all_months:
        if (year, month) not in files[kind]:
            print(f'no {kind} file for {year}-{month:02d}, so no count of {name} for that month')
            monthly_counts[name].append(numpy.nan)
            continue

        if category['source'] is None:
            df = pandas.read_parquet(files[kind][(year, month)], columns=['longitude', 'latitude'], engine='pyarrow')
        else:
            # keep only the rows from this category's data source
            df = pandas.read_parquet(files[kind][(year, month)], columns=['longitude', 'latitude', 'filetype'], engine='pyarrow')
            from_this_source = df['filetype'].astype(str).str.startswith(category['source'])
            df = df[from_this_source]
        monthly_counts[name].append(len(df))
        if len(df) == 0:
            continue

        longitude = df['longitude'].to_numpy(dtype=float)
        latitude = df['latitude'].to_numpy(dtype=float)
        usable = numpy.isfinite(longitude) & numpy.isfinite(latitude) & (latitude >= -90) & (latitude <= 90)
        no_position[name] += int(len(df) - usable.sum())
        # put every longitude on [-180, 180), whatever convention the file used
        longitude = (longitude[usable] + 180) % 360 - 180
        counts, _, _ = numpy.histogram2d(latitude[usable], longitude, bins=[lat_edges, lon_edges])
        map_counts[name] += counts

    print(f"{name}: {int(numpy.nansum(monthly_counts[name]))} profiles in {len(files[kind])} files, {no_position[name]} without a usable position")

# selected profiles that are neither Argo nor WOD would be in none of the categories above; say so if there are any
n_other = 0
for (year, month) in sorted(files['selected']):
    filetypes = pandas.read_parquet(files['selected'][(year, month)], columns=['filetype'], engine='pyarrow')['filetype'].astype(str)
    n_other += int((~filetypes.str.startswith('argo') & ~filetypes.str.startswith('wod')).sum())
if n_other > 0:
    print(f"WARNING: {n_other} selected profiles have a filetype that starts with neither 'argo' nor 'wod'; they are not in any plot.")

os.makedirs(args.output_dir, exist_ok=True)

# ---------- timeseries: one panel per category, sharing the time axis ----------

month_dates = [datetime.datetime(year, month, 1) for (year, month) in all_months]

fig, axes = plt.subplots(len(CATEGORIES), 1, figsize=(11, 10), sharex=True)
for ax, category in zip(axes, CATEGORIES):
    counts = monthly_counts[category['name']]
    # a month with no file leaves a gap in the line; the dots make sure a month with gaps on both sides still shows up
    ax.plot(month_dates, counts, color=category['color'], linewidth=2, marker='o', markersize=3, clip_on=False)
    total = int(numpy.nansum(counts))
    ax.set_title(f"{category['title']}: {total:,} total", loc='left', fontsize=11, color=TEXT_COLOR)
    ax.set_ylabel('profiles per month', fontsize=9, color=QUIET_COLOR)
    ax.set_ylim(bottom=0)
    ax.yaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter('{x:,.0f}'))
    ax.grid(axis='y', color=GRID_COLOR, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=QUIET_COLOR, labelsize=9)
    for side in ['top', 'right']:
        ax.spines[side].set_visible(False)
    for side in ['left', 'bottom']:
        ax.spines[side].set_color(GRID_COLOR)
axes[-1].xaxis.set_major_locator(matplotlib.dates.AutoDateLocator())
axes[-1].xaxis.set_major_formatter(matplotlib.dates.ConciseDateFormatter(axes[-1].xaxis.get_major_locator()))
fig.suptitle(f'Profile selection by month, run {runtag}', x=0.01, ha='left', fontsize=13, color=TEXT_COLOR)
fig.tight_layout()
timeseries_file = os.path.join(args.output_dir, 'selection_counts_timeseries.png')
fig.savefig(timeseries_file, dpi=150)
plt.close(fig)
print(f'saved {timeseries_file}')

# ---------- maps: one per category, all months added together ----------

use_coastlines = not args.no_coastlines
if use_coastlines:
    try:
        import cartopy.crs
    except ImportError:
        print('cartopy is not installed; drawing the maps without coastlines.')
        use_coastlines = False

density_colormap = matplotlib.colors.LinearSegmentedColormap.from_list('density', DENSITY_COLORS)

for category in CATEGORIES:
    name = category['name']
    counts = map_counts[name]
    on_map = int(counts.sum())

    fig = plt.figure(figsize=(11, 6))
    if use_coastlines:
        ax = fig.add_subplot(1, 1, 1, projection=cartopy.crs.PlateCarree())
        ax.coastlines(resolution='110m', color=COAST_COLOR, linewidth=0.6)
        ax.set_global()
        ax.spines['geo'].set_edgecolor(GRID_COLOR)
        gridlines = ax.gridlines(draw_labels=True, color=GRID_COLOR, linewidth=0.5)
        gridlines.top_labels = False
        gridlines.right_labels = False
        gridlines.xlabel_style = {'color': QUIET_COLOR, 'size': 9}
        gridlines.ylabel_style = {'color': QUIET_COLOR, 'size': 9}
        mesh_options = {'transform': cartopy.crs.PlateCarree()}
    else:
        ax = fig.add_subplot(1, 1, 1)
        ax.set_xlim(-180, 180)
        ax.set_ylim(-90, 90)
        ax.set_aspect('equal')
        ax.set_xticks(range(-180, 181, 60))
        ax.set_yticks(range(-90, 91, 30))
        ax.set_xlabel('longitude', fontsize=9, color=QUIET_COLOR)
        ax.set_ylabel('latitude', fontsize=9, color=QUIET_COLOR)
        ax.grid(color=GRID_COLOR, linewidth=0.5)
        ax.set_axisbelow(True)
        ax.tick_params(colors=QUIET_COLOR, labelsize=9)
        for side in ['top', 'right', 'left', 'bottom']:
            ax.spines[side].set_color(GRID_COLOR)
        mesh_options = {}

    if on_map > 0:
        # cells with no profiles are left blank, not colored
        counts_to_draw = numpy.ma.masked_where(counts == 0, counts)
        # log color scale from 1 profile up to the fullest cell (at least 10, so the scale always has some range)
        color_scale = matplotlib.colors.LogNorm(vmin=1, vmax=max(counts.max(), 10))
        mesh = ax.pcolormesh(lon_edges, lat_edges, counts_to_draw, cmap=density_colormap, norm=color_scale, **mesh_options)
        colorbar = fig.colorbar(mesh, ax=ax, orientation='horizontal', fraction=0.05, pad=0.13, aspect=40)
        colorbar.ax.xaxis.set_major_formatter(matplotlib.ticker.StrMethodFormatter('{x:,.0f}'))    # 1, 10, 100 instead of powers of ten
        colorbar.set_label(f'profiles per {args.cell_size:g}° cell (log scale)', fontsize=9, color=QUIET_COLOR)
        colorbar.ax.tick_params(colors=QUIET_COLOR, labelsize=9)
        colorbar.outline.set_visible(False)
    else:
        ax.text(0.5, 0.5, 'no profiles', transform=ax.transAxes, ha='center', va='center', fontsize=14, color=QUIET_COLOR)

    title = f"{category['title']}, run {runtag}\n{span_label}: {on_map:,} profiles on the map"
    if no_position[name] > 0:
        title += f", {no_position[name]:,} more with no usable position"
    ax.set_title(title, loc='left', fontsize=11, color=TEXT_COLOR)

    map_file = os.path.join(args.output_dir, f'selection_map_{name}.png')
    try:
        fig.savefig(map_file, dpi=150, bbox_inches='tight')
    except Exception as e:
        if use_coastlines:
            sys.exit(f'could not draw {map_file}: {e}\nIf that looks like a failed download of coastline data, run again with --no_coastlines.')
        raise
    plt.close(fig)
    print(f'saved {map_file}')
