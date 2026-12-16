# pipeline file to consume one month of data from argo nc files and prepare them for localGP;
# see README.md for broader comments on data download and preparation before this step.
# usage: see example in launch_localgp_pipelines.sh

# set your run configuration here----------------------------------------------------------------

declare runtag=$7                               # unique ID for this run
declare variable=$8        # 'absolute_salinity', 'potential_temperature', 'conservative_temperature', 'potential_density', 'mld', 'dynamic_height_anom', 'steric_hgt_anom', 'thermosteric_hgt_anom_linar', 'halosteric_hgt_anom_linear', 'thermosteric_hgt_anom', 'halosteric_hgt_anom'. Anything else will make the variable creation step a no op (ie assumes its already present).
declare level=$9                                # dbar to interpolate to if interpolation is desired; None otherwise
declare layer=${10}                         # integration layer, string CSV, in integration mode
declare selectprofiles=${12}                  # 'true' to run data selection step (slow), 'false' to use previously run data-selection step with the same runtag. Nominally should only need to run true once for a list of downstream variable computations.
declare localgp_target=$6			# LocalGP run directory the final matlab files should be placed in, typically /.../.../.../MonthlyInputs/2032_2068/.
declare argo_data_dir=$1                             # where is the relevant upstream data?
declare wod_data_dir=$2                             # where is the relevant upstream data?
declare output_dir=$3                             # where should the intermediate parquet files live?
declare year=$4                                 # year this data corresponds to
declare month=$5                                # month this data corresponds to
## you probably don't need to touch the following
declare slurmawait=${11}                      # slurm job id to wait for successful completion of, typically when blocking a bunch of levels on a single selectprofiles=true run
declare simple_downsample='False'          # set to 'True' to just take the first item in a cluster of measurements (typically for me4oh); otherwise perform a depth and resolution heuristic to choose (requires a 'pressure' vector to be present)
declare integration_mode=trapezoidal             # integration method; currently only 'trapezoidal', or None if integration not desired
declare argo_pqc='1,2'                                   # qc to keep for pressure, can be single valued (0) or string CSV ('0,1')
declare argo_tqc='1,2'                                   # qc to keep for temeprature
declare argo_sqc='1,2'                               # qc to keep for salinity
declare wod_zqc='0'
declare wod_tqc='0'
declare wod_sqc='0'
declare node_banlist='bhpc-c7-u19-10,bhpc-c7-u19-11,bhpc-c7-u19-14'          # blanca nodes causing problems
# don't touch below this line -------------------------------------------------------------------

# Input validation
if [ "$#" -ne 12 ]; then
  echo "Usage: $0 <directory contianing one month of argo upstream data> <dir containing one month of wod upstream data> <dir to write interim parquet files to> <year> <month> <LocalGP MonthlyInput dir> <runtag> <variable> <level> <layer> <slurm await code> <selectprofiles>" >&2
  exit 1
fi
if [ ! -e "$argo_data_dir" ]; then
  echo "Error: Path '$argo_data_dir' does not exist." >&2
  exit 1
fi
if [ ! -e "$wod_data_dir" ]; then
  echo "Error: Path '$wod_data_dir' does not exist." >&2
  exit 1
fi
if [ ! -e "$output_dir" ]; then
  echo "Error: Path '$output_dir' does not exist." >&2
  exit 1
fi
if ! [[ "$year" =~ ^-?[0-9]+$ ]]; then
  echo "Error: '$year' is not a valid year, YYYY." >&2
  exit 1
fi
if ! [[ "$month" =~ ^-?[0-9]+$ ]]; then
  echo "Error: '$month' is not a valid month, 1-12." >&2
  exit 1
fi

# set up some file naming
selectionfile=${output_dir}/${runtag}_${year}_${month}_selected_profiles.parquet
if [[ "$layer" != None ]]; then
    layer_tag=${layer/,/_}
    file_tag=${runtag}_${year}_${month}_${variable}_${layer_tag}
elif [[ "$level" != None ]]; then
    file_tag=${runtag}_${year}_${month}_${variable}_${level}_${level} # localgp gets weird if there isn't a shallow_deep level token, kludge in
fi
varfile=${output_dir}/${file_tag}.parquet

# profile selection: this step takes the longest but can be recycled across levels,
# so when selectprofiles==true, we do this step and then exit, with the expectation of launching the pipeline again for each level with selectprofiles=false
if [[ $selectprofiles == 'true' ]]; then
    declare argo_prep=$(sbatch --parsable --exclude $node_banlist argonc.slurm $argo_data_dir $year $month $selectionfile $argo_pqc $argo_tqc $argo_sqc $node_banlist)
    declare wod_prep=$(sbatch --parsable --exclude $node_banlist --dependency=afterok:$argo_prep wodnc.slurm $wod_data_dir $year $month $selectionfile $wod_zqc $wod_tqc $wod_sqc $node_banlist)
    echo $wod_prep
    exit
else
    declare varcreation=$(sbatch --parsable --exclude $node_banlist --dependency=afterok:$slurmawait variable_creation.slurm $selectionfile $varfile $variable $integration_mode $layer $level)
fi

# postprocessing: downsample as needed and turn into the matlab localgp expects
downsampled=${output_dir}/${file_tag}_downsampled.parquet
matlab=${output_dir}/${file_tag}.mat
declare downsample=$(sbatch --parsable --exclude $node_banlist --dependency=afterok:$varcreation downsample.slurm $varfile $downsampled $simple_downsample)
sbatch --exclude $node_banlist --dependency=afterok:$downsample matlab4localgp.slurm $downsampled $matlab ${variable} $localgp_target


