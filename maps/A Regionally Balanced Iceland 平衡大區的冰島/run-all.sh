#!/bin/bash
# 逐區跑 Vali 產生冰島各大區點池。每區跑兩個 pass,自動跳過 locations/ 已有結果的檔案:
#   1. 標準 filter(路口、三岔以上、河邊、鐵路邊)→ locations/is-N.json
#   2. 彎道 pass(60m 內有鄰點車頭方向差超過 20°)→ locations/is-N-curve.json
# 冰島路網稀疏、沒有鐵路,只用標準 filter 會砍掉八成點,所以補彎道;兩個池由 allocate.py 合併去重。
# 用法:在 repo 根目錄執行 bash "maps/A Regionally Balanced Iceland 平衡大區的冰島/run-all.sh"
# 跑之前記得先 build:dotnet build src/Vali -c Release -p:TargetFrameworks=net8.0
set -e

MAP_DIR="maps/A Regionally Balanced Iceland 平衡大區的冰島"
cd "$(dirname "$0")/../.."

mkdir -p "${MAP_DIR}/config" "${MAP_DIR}/locations"

# 8 個大區(ISO 3166-2:IS,IS-1 首都區 ~ IS-8 南部區)
REGIONS="1 2 3 4 5 6 7 8"

# 彎道判定:modulo 180 讓雙向道路的兩次經過(方向差 180°)視為平行,值 90 = 平行,
# lt 70 / gt 110 = 方向差超過 20°。Vali 的運算式取餘數要寫 modulo,不能寫 %
CURVE_EXPR="((current:DrivingDirectionAngle - DrivingDirectionAngle + 450) modulo 180) lt 70 or ((current:DrivingDirectionAngle - DrivingDirectionAngle + 450) modulo 180) gt 110"

write_config() { # $1=config 路徑 $2=大區代碼 $3=pass(std|curve)
  if [ "$3" = "curve" ]; then
    filter_block="\"neighborFilters\": [{
    \"radius\": 60,
    \"expression\": \"${CURVE_EXPR}\",
    \"bound\": \"some\"
  }],"
  else
    filter_block="\"globalLocationFilter\": \"Roads0 gt 2 or ArrowCount gte 3 or ClosestRiver lt 100 or ClosestRailway lt 100\","
  fi
  cat > "$1" <<EOFCFG
{
  "countryCodes": ["IS"],
  "subdivisionInclusions": { "IS": ["$2"] },
  "distributionStrategy": {
    "key": "EvenlyByDistanceWithinCountry",
    "fixedMinDistance": 100
  },
  ${filter_block}
  "enableDefaultLocationFilters": true,
  "output": {
    "locationTags": ["CountryCode", "Year"],
    "panoIdCountryCodes": ["*"]
  }
}
EOFCFG
}

for rg in $REGIONS; do
  code="IS-${rg}"
  for pass in std curve; do
    lc="is-${rg}"
    [ "$pass" = "curve" ] && lc="${lc}-curve"
    config_file="${MAP_DIR}/config/${lc}.json"
    output_file="${MAP_DIR}/locations/${lc}.json"

    if [ -f "$output_file" ]; then
      echo "SKIP $code ($pass)"
      continue
    fi

    [ -f "$config_file" ] || write_config "$config_file" "$code" "$pass"

    echo "--- Running $code ($pass, $(date +%H:%M:%S)) ---"
    "src/Vali/bin/Release/net8.0/Vali.exe" generate --file "$config_file" 2>&1 | grep -E "locations saved|Exception|OutOfMemory|rror" || echo "  WARN: $code ($pass) no output match"

    vali_output="${MAP_DIR}/config/${lc}-locations.json"
    if [ -f "$vali_output" ]; then
      mv "$vali_output" "$output_file"
    fi
    rm -f "${MAP_DIR}/config/${lc}-subdivision-distribution.txt"
  done
done

echo ""
echo "=== 完成 ==="
ls -1 "${MAP_DIR}/locations" | wc -l
