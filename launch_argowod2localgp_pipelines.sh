# user entrypoint for running ocean_pipeline over a complete dataset
# usage: set your run parameters in pipeline4localgp.sh and here, then bash launch_localgp_pipelines.sh

# config ---------------------------
runtag=AW20261217
variable=potential_temperature
levels=(15_20 15_300 300_700 700_1000 700_1850 1800_1850)
#levels=(240 260 280 300 320)
startyear=1993 # inclusive
endyear=2025   # inclusive
argo_sorteddir=/scratch/alpine/wimi7695/argo_doi_2026/sorted # whatever $target_dir/sorted was when you ran dl_sort.sh
wod_sorteddir=/scratch/alpine/wimi7695/wod/
output_sorteddir=/scratch/alpine/wimi7695/argowod/AW20261217
rundir=/scratch/alpine/wimi7695/localGP_results
localgpdir=/pl/active/giglio/localGP/localGP # a blank copy of the localGP repo, https://github.com/argovis/localGP, with MasksInput populated and an empty MonthlyInput dir.
# end config -----------------------

camelvar=$(echo $variable | sed -E 's/_([a-z])/\U\1/g')

## copy localGP repo for each layer
mkdir -p ${rundir}/${variable}/${runtag}
for level in "${levels[@]}"; do
    mkdir ${rundir}/${variable}/${runtag}/${level}
    cp -r ${localgpdir}/. ${rundir}/${variable}/${runtag}/${level}/.
    mkdir ${rundir}/${variable}/${runtag}/${level}/MonthlyInput/${startyear}_${endyear}
done

## launch pipelines
for ((year=startyear; year<=endyear; year++)); do
    for month in {1..12}; do
        monthstring=$(printf "%02d" "$month")
        mkdir -p ${output_sorteddir}/${year}_${monthstring}
        prep_id=$(bash pipeline_argoncwodnc2localgp.sh ${argo_sorteddir}/${year}_${monthstring} ${wod_sorteddir}/${year}_${monthstring} ${output_sorteddir}/${year}_${monthstring} $year $month 0xDEADBEEF $runtag $variable 0xDEADBEEF 0xDEADBEEF 0xDEADBEEF true)
        for level in "${levels[@]}"; do
            if [[ "$level" =~ ^[0-9]+_[0-9]+$ ]]; then
                level_label="$level"
                bash pipeline_argoncwodnc2localgp.sh ${argo_sorteddir}/${year}_${monthstring} ${wod_sorteddir}/${year}_${monthstring} ${output_sorteddir}/${year}_${monthstring} $year $month ${rundir}/${variable}/${runtag}/${level}/MonthlyInput/${startyear}_${endyear}/${camelvar}_${monthstring}_${year}_${level_label}.mat $runtag $variable None "${level//_/,}" $prep_id false
            else
                level_label="${level}_${level}"
                bash pipeline_argoncwodnc2localgp.sh ${argo_sorteddir}/${year}_${monthstring} ${wod_sorteddir}/${year}_${monthstring} ${output_sorteddir}/${year}_${monthstring} $year $month ${rundir}/${variable}/${runtag}/${level}/MonthlyInput/${startyear}_${endyear}/${camelvar}_${monthstring}_${year}_${level_label}.mat $runtag $variable "${level//_/,}" None $prep_id false
            fi
        done
    done
done


