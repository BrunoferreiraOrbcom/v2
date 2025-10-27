/* Upsert into fact_cost_line_daily */
;WITH src_raw AS (
    SELECT 
        dd.date_id,
        dv.vehicle_id,
        /* Map event type → cost code (string); we’ll resolve ID later */
        CASE 
            WHEN et.Code = '05'   THEN 'MAINT'
            WHEN et.Code = '210'  THEN 'OTHERS'
            WHEN et.Code = '04'   THEN 'ACCIDENT'
            WHEN et.Code = '06'   THEN 'MAINT'
            WHEN et.Code = 'KMS'  THEN 'OTHERS'
            WHEN et.Code = 'IUC'  THEN 'TAXES'
            WHEN et.Code = 'MAIN' THEN 'MAINT'
            WHEN et.Code = 'TYR'  THEN 'MAINT'
            WHEN et.Code = 'MLT'  THEN 'FINES'
            WHEN et.Code = 'INS'  THEN 'INSURANCE'
            WHEN et.Code = 'PINS' THEN 'ACCIDENT'
            ELSE 'OTHERS'
        END AS mapped_cost_code,
        CAST(IIF(fe.RealCost=0,fe.ExpectedCost,fe.RealCost) AS DECIMAL(12,2)) AS amount,
        CAST('FLEET' AS NVARCHAR(100)) AS source_system
    FROM JAT_FM_ORB_AI.dbo.FM_EVENTS              AS fe
    INNER JOIN JAT_FM_ORB_AI.dbo.FM_EVENT_TYPE    AS et
        ON et.ID = fe.EventTypeId
    INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date   AS dd
        ON dd.[date] = CAST(fe.EventDate AS DATE)
    INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle AS dv
        ON dv.vehicle_key = fe.FleetId
	WHERE  et.Code != 'IPO'

	UNION

		SELECT 
			MIN(dd.date_id) date_id,
			dv.vehicle_id,
			'INSPECT' AS mapped_cost_code,
			SUM(CAST(IIF(fe.RealCost=0,fe.ExpectedCost,fe.RealCost) AS DECIMAL(12,2))) AS amount,
			CAST('FLEET' AS NVARCHAR(100)) AS source_system
		FROM JAT_FM_ORB_AI.dbo.FM_EVENTS              AS fe
		INNER JOIN JAT_FM_ORB_AI.dbo.FM_EVENT_TYPE    AS et
			ON et.ID = fe.EventTypeId
		INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date   AS dd
			ON dd.[date] = CAST(fe.EventDate AS DATE)
		INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle AS dv
			ON dv.vehicle_key = fe.FleetId
		WHERE 
			et.Code = 'IPO'
		GROUP BY 
			vehicle_id, dd.year

	UNION

	SELECT 
		dim_date.date_id,
		dim_vehicle.vehicle_id,
		dim_cost_type.cost_type_code mapped_cost_code,
		fuel.Value,
		'FLEET'
	FROM JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle dim_vehicle
	INNER JOIN JAT_FM_ORB_AI.dbo.FM_FUEL_EXPENSES fuel
		ON fuel.FleetId = dim_vehicle.vehicle_key
	INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date dim_date
		ON dim_date.date = CAST(fuel.Date AS DATE)
	INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type dim_cost_type
		ON dim_cost_type.cost_type_code = 'FUEL'
		
	UNION

	SELECT 
		dim_date.date_id,
		dim_vehicle.vehicle_id,
		dim_cost_type.cost_type_code mapped_cost_code,
		tolls.Value,
		'FLEET'
	FROM JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle dim_vehicle
	INNER JOIN JAT_FM_ORB_AI.dbo.FM_TOLLS_EXPENSES tolls
		ON tolls.FleetId = dim_vehicle.vehicle_key
	INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date dim_date
		ON dim_date.date = CAST(tolls.DateStart AS DATE)
	INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type dim_cost_type
		ON dim_cost_type.cost_type_code = 'TOLLS'
),
agg AS (
    /* Aggregate to (date_id, vehicle_id, cost_type_code) to avoid duplicates */
    SELECT
        r.date_id,
        r.vehicle_id,
        r.mapped_cost_code,
        SUM(r.amount) AS amount,
        MIN(r.source_system) AS source_system
    FROM src_raw r
    GROUP BY r.date_id, r.vehicle_id, r.mapped_cost_code
),
resolved AS (
    /* Resolve cost_type_id once */
    SELECT
        a.date_id,
        a.vehicle_id,
        ct.cost_type_id,
        a.amount,
        a.source_system
    FROM agg a
    INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type ct
        ON ct.cost_type_code = a.mapped_cost_code AND ct.is_active = 1
)

MERGE JAT_FM_ORBCOM_FORECAST.dbo.fact_cost_line_daily AS tgt
USING (
    SELECT date_id, vehicle_id, cost_type_id, amount, source_system
    FROM resolved
) AS src
ON  tgt.date_id     = src.date_id
AND tgt.vehicle_id   = src.vehicle_id
AND tgt.cost_type_id = src.cost_type_id
WHEN MATCHED THEN
    UPDATE SET
        tgt.amount        = src.amount,
        tgt.source_system = src.source_system,
        tgt.created_at    = SYSUTCDATETIME()
WHEN NOT MATCHED THEN
    INSERT (date_id, vehicle_id, cost_type_id, amount, source_system)
    VALUES (src.date_id, src.vehicle_id, src.cost_type_id, src.amount, src.source_system);
GO

xxxxxxxxxxx

SELECT 
	dim_date.date_id,
	dim_vehicle.vehicle_id,
	dim_cost_type.cost_type_id,
	dim_cost_type.cost_type_name,
	fmevent_type.Name,
	fmevent.RealCost,
	'FLEET',
	GETDATE()
FROM JAT_FM_ORB_AI.dbo.FM_EVENTS fmevent
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date dim_date
	ON dim_date.date = CAST(fmevent.EventDate AS DATE)
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle dim_vehicle
	ON dim_vehicle.vehicle_key = fmevent.FleetId
INNER JOIN JAT_FM_ORB_AI.dbo.FM_EVENT_TYPE fmevent_type
	ON fmevent_type.ID = fmevent.EventTypeId
LEFT JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type dim_cost_type
	ON dim_cost_type.cost_type_code = 
		CASE WHEN fmevent_type.Code = '05' THEN 'MAINT'
			 WHEN fmevent_type.Code = '210' THEN 'OTHERS'
			 WHEN fmevent_type.Code = '04' THEN 'ACCIDENT'
			 WHEN fmevent_type.Code = '06' THEN 'MAINT'
			 WHEN fmevent_type.Code = 'KMS' THEN 'OTHERS'
			 WHEN fmevent_type.Code = 'IPO' THEN 'INSPECT'
			 WHEN fmevent_type.Code = 'IUC' THEN 'TAXES'
			 WHEN fmevent_type.Code = 'MAIN' THEN 'MAINT'
			 WHEN fmevent_type.Code = 'TYR' THEN 'MAINT'
			 WHEN fmevent_type.Code = 'MLT' THEN 'FINES'
			 WHEN fmevent_type.Code = 'INS' THEN 'INSURANCE'
			 WHEN fmevent_type.Code = 'PINS' THEN 'ACCIDENT'
		ELSE 'OTHERS'
		END

UNION

SELECT 
	dim_date.date_id,
	dim_vehicle.vehicle_id,
	dim_cost_type.cost_type_id,
	dim_cost_type.cost_type_name,
	dim_cost_type.cost_type_name,
	fuel.Value,
	'FLEET',
	GETDATE()
FROM JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle dim_vehicle
INNER JOIN JAT_FM_ORB_AI.dbo.FM_FUEL_EXPENSES fuel
	ON fuel.FleetId = dim_vehicle.vehicle_key
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date dim_date
	ON dim_date.date = CAST(fuel.Date AS DATE)
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type dim_cost_type
	ON dim_cost_type.cost_type_code = 'FUEL'

UNION

SELECT 
	dim_date.date_id,
	dim_vehicle.vehicle_id,
	dim_cost_type.cost_type_id,
	dim_cost_type.cost_type_name,
	dim_cost_type.cost_type_name,
	tolls.Value,
	'FLEET',
	GETDATE()
FROM JAT_FM_ORBCOM_FORECAST.dbo.dim_vehicle dim_vehicle
INNER JOIN JAT_FM_ORB_AI.dbo.FM_TOLLS_EXPENSES tolls
	ON tolls.FleetId = dim_vehicle.vehicle_key
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date dim_date
	ON dim_date.date = CAST(tolls.DateStart AS DATE)
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_cost_type dim_cost_type
	ON dim_cost_type.cost_type_code = 'TOLLS'
