#!/bin/bash
# 逐縣市跑 Vali 產生台灣各縣市點池。每縣市跑兩個 pass,自動跳過 locations/ 已有結果的檔案:
#   1. 標準 filter(路口、三岔以上、河邊、鐵路邊)→ locations/{縣市}.json
#   2. 彎道 pass(60m 內有鄰點車頭方向差超過 20°)→ locations/{縣市}-curve.json
# 台灣山區公路(中橫、南橫、蘇花、各縣道)與離島環島路岔路少、沒鐵路,只用標準 filter
# 會把這些路段幾乎砍光,所以補彎道;兩個池由 allocate.py 合併去重。
# 用法:在 repo 根目錄執行 bash "maps/A County-Balanced Taiwan 平衡縣市的台灣/run-all.sh"
# 跑之前記得先 build:dotnet build src/Vali -c Release -p:TargetFrameworks=net8.0
set -e

MAP_DIR="maps/A County-Balanced Taiwan 平衡縣市的台灣"
cd "$(dirname "$0")/../.."

mkdir -p "${MAP_DIR}/config" "${MAP_DIR}/locations"

COUNTIES="CHA CYI CYQ HSQ HSZ HUA ILA KEE KHH KIN LIE MIA NAN NWT PEN PIF TAO TNN TPE TTT TXG YUN"

# 點池湊不到配額的小縣市改用 50m 間距。實測基隆在 100m 下,最近鄰距離有
# 兩成貼著 100m 下限,老市區街廓只隔 50~80m 的路口被迫二選一;放寬到 50m
# 點數幾乎翻倍。其餘縣市點池早就超過配額,維持 100m。兩個 pass 用同一個間距,
# allocate.py 合併時也用同一個距離去重(見 MERGE_MIN_DIST_M)。
DENSE_COUNTIES="KEE PEN KIN LIE"

# 彎道判定:modulo 180 讓雙向道路的兩次經過(方向差 180°)視為平行,值 90 = 平行,
# lt 70 / gt 110 = 方向差超過 20°。Vali 的運算式取餘數要寫 modulo,不能寫 %
CURVE_EXPR="((current:DrivingDirectionAngle - DrivingDirectionAngle + 450) modulo 180) lt 70 or ((current:DrivingDirectionAngle - DrivingDirectionAngle + 450) modulo 180) gt 110"

write_config() { # $1=config 路徑 $2=縣市代碼 $3=pass(std|curve) $4=最小間距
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
  "countryCodes": ["TW"],
  "subdivisionInclusions": { "TW": ["$2"] },
  "distributionStrategy": {
    "key": "EvenlyByDistanceWithinCountry",
    "fixedMinDistance": $4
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

for c in $COUNTIES; do
  code="TW-${c}"
  min_distance=100
  case " $DENSE_COUNTIES " in *" $c "*) min_distance=50 ;; esac

  for pass in std curve; do
    lc=$(echo "$c" | tr 'A-Z' 'a-z')
    [ "$pass" = "curve" ] && lc="${lc}-curve"
    config_file="${MAP_DIR}/config/${lc}.json"
    output_file="${MAP_DIR}/locations/${lc}.json"

    if [ -f "$output_file" ]; then
      echo "SKIP $code ($pass)"
      continue
    fi

    [ -f "$config_file" ] || write_config "$config_file" "$code" "$pass" "$min_distance"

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
