# JioMotive cloud API notes

Unofficial notes on the cloud API used by the JioThings / JioMotive mobile app, worked out by reverse engineering the app and checking against a live account. Checked against live responses in December 2026 with one JCR1440V dongle in one car. Jio can change any of this without notice, and other devices or account types may differ.

Placeholders: `<pdId>` is the device id, `<userName>` is the account's `userName` from `/users/identity`, `<imei>` is the dongle IMEI.

## Hosts

| Host | Purpose |
|---|---|
| `https://jiotags.jvts.net` | JioThings account login (OTP) |
| `https://jap.jio.com` | Vehicle data API and OAuth |
| `tcp://jap.vts.jio.com:1883` | Live telemetry (plain MQTT, no TLS) |

Data requests to `jap.jio.com` are plain JSON with no request signing and no body encryption.

## Authentication

1. `POST jiotags.jvts.net/api/v1/accounts/get-otp/` with JSON `{"username": "<msisdn>"}` sends an OTP by SMS.
2. `POST jiotags.jvts.net/api/v1/accounts/login/` with `{"username": "<msisdn>", "password": "<otp>", "platform": "mobile"}`. The response's `payload.token` is a login JWT.
3. `POST jap.jio.com/oauth/idam` (form-encoded, header `Jio-Motive: true`) with `token=<login JWT>`, `phone=<msisdn>`, `type=jioThing`, `packageName=com.jio.consumer.jiothings`. Returns `access_token`, `refresh_token`, `expires_in`.
4. Refresh: `POST jap.jio.com/oauth/token` (form-encoded) with `grant_type=refresh_token`, `refresh_token`, `client_id=apiOne`, `client_secret=apiOne`. These client values are the app's own.

All data requests send `Authorization: Bearer <access_token>` and `Jio-Motive: true`.

Notes:

- The access token lasts about 30 minutes. The refresh token's lifetime is unknown.
- There is one session per account. Logging in via OTP signs the phone app out. Logging into the app again afterwards did not invalidate a refresh token already held elsewhere.
- Rejected refresh tokens come back as 400/401/403.
- In request paths, the user id is the `userName` string (looks like `idam...@ril.com`) from `GET /users/identity`, not the numeric user id. Some placeholders are capitalised (`{UserId}`) in the app but the same value works.

## Finding the device

`GET /b2c/share/devices/getuser/<userName>` returns `data.devices.vehicle[]`, each with a `device[]` list. A device object has `pdid`, `imei`, and the live MQTT credentials `clientmqttuser` and `clientmqttpass`. It also has `milStatus`, `ignitionStatus` and `idle` as plain booleans (present even while the dongle sleeps), `dongleState`, `firmwareVersion`, `deviceType`, `subscriptionStatus`, and `subStartDate`/`subEndDate` in epoch ms.

## Vehicle status

`GET /vehiclesystemstatus/devices/<pdId>` returns `data.vehicleSystemStatus` with GPS and OBD data, plus `data.vehicleStatus` (`MOVING` and others).

- `location`: `latitude` and `longitude` (numbers here, unlike the MQTT stream), `kmphSpeed`, `speed` (m/s), `avgSpeed`, `maxSpeed`, `vehicleCourse` (string), `sts`, `lastKnownLocation`.
- `dongleConnectionStatus.dongleState`, `gpsOdometerKm` (km tracked by GPS since the dongle was installed: 1.46 on day one, 199.5 ten days later), `pdid`, and `data.maxSpeedLimit` (the overspeed limit set in the app, a string).
- `vbat.currentVoltage`: car battery voltage, as a **string**.
- OBD values are objects like `{"sts": <ms>, "value": 1614.0, "unit": "rpm"}`; `milStatus`, `ignitionStatus` and `idleStatus` have a boolean `value` and no unit (per the app's model). Seen: `engineRPM`, `speed` (OBD speed in km/h), `ignitionStatus`, `idleStatus`, `milStatus`, `vin`, `controlModuleVoltage`, `engineCollantTemperature` (sic), `intakeAirTemperature`, `ambientAirTemp`, `catalystTempB1S1`, `absoluteThrottlePosition`, `relativeThrottlePosition`, `acceleratorPedalPositionD`/`E`, `calculatedEngineLoadValue`, `intakeManifoldAbsolutePressure`, `absoluteBarometricPressure`, `commandedEGR`, `timeSinceEngineStart`, `typeOfFuel`, `distanceTravelledWhileMILisActivated`, `distancesinceDTCscleared`, `warmupSinceDTCCleared`. Which ones appear depends on the car.

- OBD fields stop updating at ignition off and keep their last values. Check each field's own `sts`.
- `ignitionStatus` and `idleStatus` appear only while the dongle is awake. On the test car `milStatus`, `engineCollantTemperature`, `calculatedEngineLoadValue` and `engineRPM` were also missing while parked, while throttle, voltages, pressures and catalyst temperature kept their last values.
- `GET /vehiclesystemstatus/location/devices/<pdId>` returns a smaller set: `location`, `speed`, `engineRPM`, `ignitionStatus` and `dongleConnectionStatus`.

Dongle states seen: `Sleep` (parked), `Connected` (awake, wakes with the ignition), `ConnectionLost`.

`GET /devices/diagnosis/<imei>?lat=<lat>&longs=<lon>` (note the parameter is `longs`) returns `data.checkNearbyDeviceStatus` with `isGPSInRange`, `isIgnitionOn`, `ignitionStatusUpdatedTime`, `dongleState` and `firmwareVersion`. It works while the dongle sleeps, so it is a source for the last known ignition state.

## Alerts

`GET /devices/<pdId>/alerts?start=<ms>&end=<ms>&page=<n>&size=<n>`

- Newest first. `page` is zero-indexed. The response has `elements[]` and `page: {number, size, total}`.
- Events reach the cloud about 15 s after their `eventTimestamp`.

Alert fields: `alertId`, `type`, `name`, `read`, `eventTimestamp`, `uploaded`, `created`, `data`. Types seen:

- `IGNITION_ALERT`: `data.ignitionState` is the string `"true"` or `"false"`, plus `data.latitude` and `data.longitude` as strings. The name reads like "`<Vehicle>` - Engine started".
- `GeoFenceBreach`: `data.latitude`/`longitude` as strings, and `data.value` with `in`, `out` and `changes` as lists of geofence ids. Empty lists are left out.
- `OVERSPEEDING`: comes in pairs. `data.overspeeding` is `"true"` when the speed goes over `maxSpeedLimit` and `"false"` when it is back to normal ("current speed is 74 kmph"); `data.value` is the speed as a string and `data.unit` is `kmph`.
- `DONGLE_REMOVAL`: `data.value` is `"false"` when the dongle is plugged in ("Dongle has been connected"); presumably `"true"` on removal.

Alert types the account can have (`GET /b2c/getalerts/<userName>`, `alerts[].alertName`): `GeoFenceBreach`, `TowAlert`, `Idle`, `DocumentExpiry`, `DocumentExpired`, `DONGLE_REMOVAL`, `OVERSPEEDING`, `MAINTENANCE_REMINDER`, `IGNITION_ALERT`, `LOW_BATTERY`, `TIMEFENCE_BREACH_ALERT`, `EXPORT_TRIP_REPORT`, `TRIP_DRIVING_SCORE`, `B2C_SEC_USER_STATUS`, `DEVICE_TAMPER`, `DEVICE_LOW_BATTERY`, `DEVICE_TAMPER_CORRECTION`, `POWER_DISCONNECT`, `SIM_CHANGED_STATUS`, `HARSH_BRAKING`, `RAPID_ACCELERATION`, `VEHICLE_IMMOBILIZER_ENGAGED`, `VEHICLE_IMMOBILIZER_DISENGAGED`. Fault types (`faults[].alertName`): `EmissionSystemIssues`, `FuelandAirMeteringIssues`, `SensorCircuitIssues`, `VehicleSpeedSensorIssues`, `FuelSystemIssues`, `IgnitionSystemIssues`, `TransmissionIssues`, `Turbocharger_SuperchargerIssues`, `EnginePerformanceIssues`, `OtherIssues`, `DTC`. The app also knows `ACCIDENT_DETECTION` and `DONGLE_LOOSE_ALERT`. Its alert `data` model has fields including `dtc`, `description`, `currentVoltage`, `overspeeding`, `parkedLatitude`/`parkedLongitude`, `odometerReading`, `serviceDate` and `expiryDate`. Only the types listed above with details have been seen live.

## Trips

`POST /tripanalysis/userDevices/<userName>` with body:

```json
{"pdids": ["<pdId>"], "starttime": 0, "endtime": 0, "page": 0, "size": 20, "skiproutedata": false}
```

Times are epoch milliseconds. With `skiproutedata: false` each trip includes its route.

Response shape: `elements[].tripAnalysisDetails[].tripAnalysis[]`, with `page: {number, size, total}` and `elements[].tripAnalysisSummary.totalTrips`. A trip has `id`, `tripType`, `summary`, `latLongs`, `halts` and `moving`.

- `summary`: `tripStartTimestamp`, `tripEndTimestamp`, `totalGPSDistanceMetres`, `avgGPSSpeed`, `maxGPSSpeed`, `totalRunningTimeMins`, `driverBehaviorSummary`, `startLocation`, `endLocation`, `startAddress`, `endAddress` (reverse-geocoded). The odometer-based fields were unreliable.
- `summary` also has `driverBehaviorSummary[]` (`noOfRapidAcceleration`, `noOfRapidDeceleration`, `noOfOverSpeed`, `noOfHarshBreak`, `noOfSharpTurn`, `noOfLaneChange` and `rating` out of 5), `shortStartAddress`/`shortEndAddress` (locality, district and pin code), `fuelMileage` and `routeDeviation`. The trip itself also has `canMaxSpeed` and `canAvgSpeed` (strings, from OBD speed) and `moving[]` segments.
- Trips are newest first.
- A trip ends after 30 minutes with the engine off. Over 30 days, every engine-off stop of up to 26 minutes was inside a trip (one trip had four), and the shortest gap between two trips was 45 minutes. `moving[]` has one segment per driving stretch.
- `latLongs[]`: `latitude`, `longitude`, `ts` (ms), `heading`, `kmphSpeed`, `speed` (metres per second), `obdSpeed`, `speedMapping`. Points are roughly 5 to 45 seconds apart.

Also: `GET /tripanalysis/device/<pdId>?starttime=<ms>&endtime=<ms>` or `?getLastTripOnly=true`, with the same shape, paged. Here `latLongs` is a list of segments, each a list of points, instead of one flat list.

**Short trips are missing.** Trips under roughly 1 km (and zero-distance ignition cycles) did not appear in the app or in these endpoints, but were present in the emailed Excel report below. The cause is not confirmed.

### Insight reports

`GET /b2c/insights/<kind>/<period>report/<pdId>?startdate=<ms>&enddate=<ms>`, where `<kind>` is one of `disttravelled`, `drivingbehaviour`, `tripanalysis` and `<period>` is `weekly` or `monthly`. All six take `startdate` and `enddate`; the 412 text on the monthly trip report mentioning start and end time is misleading. The trip report counts only trips the trip API knows about (`distanceTravelled_Km`, `totalTrips`, `personalTrips`, `businessTrips`, `tripsByDay`, and so on).

Shapes (weekly, last 7 days):

- `tripanalysis`: `distanceTravelled_Km`, `totalTrips`, `personalTrips`, `businessTrips`, `averageTripSpeed_Kmph`, `totalTripTimeSpend_Sec`, `tripsByDay` keyed `DD-MM-YYYY`.
- `disttravelled`: `distanceTravelled` with `drivingTime_Min`, `idleTime_Min`, `haltTime_Min`, `totalTripTime_Min`, `distanceTravelled_Km`, `numOfHaults`, `averageTripSpeed_Kmph`; plus `distanceTraveledbyDay`.
- `drivingbehaviour`: `drivingBehaviour` with the same counts as a trip's `driverBehaviorSummary` and `rating`; plus `drivingBehaviourbyDay`.

### Emailed trip report

`GET /tripanalysissummary/device/<pdId>?starttime=<ms>&endtime=<ms>&userId=<userName>&emailId=<email>` replies that the request is being processed. A no-reply Jio address then emails an Excel report to `emailId` (the email set in the app). It has one row per trip, including short ones: start and end coordinates, times and addresses, distance, duration, average speed and a driving score. It contains no route points.

## Live telemetry (MQTT)

- Broker `jap.vts.jio.com:1883`, no TLS. Username and password come from `getuser`. Client id `<userName lowercased>_<pdId>`. The app uses a 5 s keepalive, and 30 s also works.
- Topics, QoS 0: `Prd/IN/clientsubscription/<pdId>/location`, `.../VehicleSpeed`, `.../EngineRPM`. Subscribing to `#` is denied.

Nothing is published until a `start` trigger is sent:

`POST /triggers/devices/<pdId>` with

```json
[{"type": "Speed", "value": "start", "source": "mobile"},
 {"type": "RPM", "value": "start", "source": "mobile"},
 {"type": "LiveTracking", "value": "start", "source": "mobile"}]
```

The app always sends all three types together. `"value": "stop"` ends the stream. Repeating `start` is harmless.

Payloads, about 1 Hz each:

```json
{"Data": {"latitude": "..", "longitude": "..", "kmphSpeed": 27.77, "speed": "7.71",
          "heading": "111", "isLastKnownLocation": "false", "Altitude": "", "accuracyMeters": ""},
 "SubscriptionType": "Location", "Timestamp": 1700000000000, "Timezone": 330}
{"Data": {"unit": "kmph", "value": "28.000000"}, "SubscriptionType": "VehicleSpeed", "Timestamp": 0, "Timezone": 330}
{"Data": {"unit": "rpm", "value": "1614.000000"}, "SubscriptionType": "EngineRPM", "Timestamp": 0, "Timezone": 330}
```

In `location`, latitude and longitude are strings and `speed` is metres per second. `Timezone` is in minutes.

Behaviour:

- A `start` sent while the dongle sleeps is held by the cloud. The stream begins about 12 s after the dongle wakes, so roughly the first 12 s of a trip are missing.
- At ignition off, `VehicleSpeed` and `EngineRPM` end with a final `0` (plus an occasional stray `EngineRPM` 0 shortly after). `location` keeps arriving for about 5 minutes, then stops.
- When the dongle loses signal mid-drive the stream pauses and resumes after reconnecting.

## Geofences

- `GET /geofence/users/<userName>` lists them.
- `POST /geofence/users/<userName>` creates, with a JSON list of objects:

```json
{"geofenceName": "..", "geofenceType": "CIRCLE",
 "fenceCoOrdinates": {"radius": 100, "coOrdinates": [{"index": 0, "x": 0.0, "y": 0.0}]},
 "deviceMapping": {"assigned": [{"pdid": "<pdId>"}]}}
```

  `x` is latitude and `y` is longitude. `CIRCLE`: point 0 is the centre, followed by the north, south, west and east edge points, and `radius` is in metres. `POLYGON`: the vertices in order, the first one not repeated, `radius` 0. The response contains the created fence with its `geofenceId`.
- `DELETE /geofence/users/<userName>/regions/<fenceId>` deletes. A 405 means the id was empty.
- Updating (re-POST with `geofenceId`) is untested.

## Other behaviour

- Empty data usually returns 404 with an application code (for example `FMS-52` for an empty fuel log, also seen on the maintenance reminder) rather than an empty list. Some endpoints instead return 200 with an empty list, and `/route/details/...` returns 200 with `responseStatus: [{"code": "204"}]`.
- A transient 500 with a Redis error was seen once on the maintenance reminder endpoint.
- Many responses carry `responseStatus: {code, message, serverTime}` (`code` is a string). Others, such as alerts, trips, reports and documents, return their data at the top level.

## Other reads

These all answered 200. The bridge doesn't use them, but the client has a method for each.

| Path | Returns |
|---|---|
| `GET /users/identity`, `/users/name/<userName>` | Profile: `userId`, `userName`, `mobileNo`, tenant and site |
| `GET /b2c/vehiclesystemstatus/devices/<userName>` | `vehicles[]`: name, registration, `currentLocation`, `vehicleStatus`, subscription dates |
| `GET /b2c/insights/...` | See [insight reports](#insight-reports) |
| `GET /devices/firmware/<pdId>` | `data.deviceDetails.firmwareVersion` |
| `GET /devices/count/<pdId>/<userName>` | `data`: `documentCount`, `geofenceCount`, `timefenceCount`, `faultCount`, `withoutFaultCount`, `fuelCount`, `maintenanceCount`, `accidentCount`, `b2cSecondaryUsersCount`, `ownerType` |
| `GET /documents/users/<userName>/devices/<pdId>` | `documents[]` |
| `GET /eventrecord/users/<userName>/devices/<pdId>` | `maintenanceRecord[]`, `accidentRecord[]` |
| `GET /log/fuel/users/<userName>/devices/<pdId>?starttime=&endtime=` | Fill-ups entered by hand in the app. `fuelLogDetails.fuelLogs[]`: `fuelFilled {value, unit}`, `fuelPrice {unitPrice, totalPrice, paymentMode, unit}`, `odoMeterReading {value, unit}`, `fuelType` (e.g. `CNG`), `filledDate`; and `fuelStatistics`. 400 without the time range, 404 `FMS-52` when empty |
| `GET /b2c/share/device/primaryuser/<pdId>` | Primary user's id and mobile number |
| `GET /b2c/share/devices/secondary/<pdId>?active=true` | Secondary users |
| `GET /b2c/getalerts/<userName>` | Alert and fault types with `isEnabled` |
| `GET /timefence/users/<userName>` | Time fences, paged |
| `GET /b2c/maintenance/category` | Maintenance categories |
| `GET /devices/b2c/SIMActivationStatus?imei=` | Device, SIM (ICCID, MSISDN) and subscription record. Sensitive. |
| `GET /devices/masterdevicelistByRsnIMEI?imei=` | Similar device and SIM record. Sensitive. |

`/b2c/vehicleimage/<pdId>` is an upload (`POST`); a `GET` returns 405. `/route/details/...` returns `responseStatus` code `204` when no route is planned. Time fences, documents, maintenance and accident records returned empty lists on the test account.
