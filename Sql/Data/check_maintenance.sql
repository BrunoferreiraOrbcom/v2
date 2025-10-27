--- MAINT forecast
SELECT *
FROM (
	SELECT 
		d.year,
		d.month,
		COUNT(distinct vehicle_id) vehicle,
		SUM(p50_amount) amount
	FROM forecast_cost_monthly A
	INNER JOIN dim_date d on d.date_id = a.date_id
	INNER JOIN dim_cost_type ct on ct.cost_type_id = a.cost_type_id
	WHERE ct.cost_type_code='MAINT'
	GROUP BY 
			d.year,
			d.month

	UNION

	SELECT 
			d.year,
			d.month,
			COUNT(distinct vehicle_id) vehicle,
			SUM(amount)
	FROM fact_cost_line_daily f
	INNER JOIN dim_date d on d.date_id = f.date_id
	INNER JOIN dim_cost_type ct on ct.cost_type_id = f.cost_type_id
	WHERE ct.cost_type_code='MAINT'
	GROUP BY 
			d.year,
			d.month
) RESULTS
ORDER BY RESULTS.Year, RESULTS.Month


--- MAINT ETL
SELECT *
FROM (
SELECT 
		d.year,
		d.month,
		COUNT(distinct vehicle_id) vehicle,
		SUM(amount) amout, 
		'fact' source
FROM fact_cost_line_daily f
INNER JOIN dim_date d on d.date_id = f.date_id
INNER JOIN dim_cost_type ct on ct.cost_type_id = f.cost_type_id
WHERE ct.cost_type_code='MAINT'
GROUP BY 
		d.year,
		d.month

UNION

SELECT 
	YEAR(EventDate) Year,
	MONTH(EventDate) Month,
	COUNT(distinct FleetId) vehicle,
	SUM(CAST(IIF(fe.RealCost=0,fe.ExpectedCost,fe.RealCost) AS DECIMAL(12,2))) FuelCosts, 
	'fleet' source
FROM JAT_FM_ORBCOM_AI.dbo.FM_EVENTS  AS fe
INNER JOIN JAT_FM_ORBCOM_AI.dbo.FM_EVENT_TYPE AS et
    ON et.ID = fe.EventTypeId
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date   AS dd
    ON dd.[date] = CAST(fe.EventDate AS DATE)
WHERE et.Code IN ('05','06','MAIN','TYR') 
GROUP BY
	YEAR(EventDate),
	MONTH(EventDate)

) RESULTS
ORDER BY RESULTS.Year, RESULTS.Month


SELECT 
	COUNT(distinct FleetId) vehicle
FROM JAT_FM_ORBCOM_AI.dbo.FM_EVENTS  AS fe
INNER JOIN JAT_FM_ORBCOM_AI.dbo.FM_EVENT_TYPE AS et
    ON et.ID = fe.EventTypeId
INNER JOIN JAT_FM_ORBCOM_FORECAST.dbo.dim_date   AS dd
    ON dd.[date] = CAST(fe.EventDate AS DATE)
WHERE et.Code IN ('05','06','MAIN','TYR') 