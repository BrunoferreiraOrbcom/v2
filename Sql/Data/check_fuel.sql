--- FUEL Forecast
SELECT *
FROM (
	SELECT 
		d.year,
		d.month,
		COUNT(distinct vehicle_id) number_of_vehicles,
		SUM(p50_amount) amount
	FROM forecast_cost_monthly A
	INNER JOIN dim_date d on d.date_id = a.date_id
	WHERE A.cost_type_id = 1
	GROUP BY 
			d.year,
			d.month

	UNION

	SELECT 
			d.year,
			d.month,
			COUNT(distinct vehicle_id) number_of_vehicles,
			SUM(amount) amount
	FROM fact_cost_line_daily f
	INNER JOIN dim_date d on d.date_id = f.date_id
	WHERE f.cost_type_id = 1
	GROUP BY 
			d.year,
			d.month
) RESULTS
ORDER BY RESULTS.Year, RESULTS.Month


--- FUEL ETL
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
WHERE f.cost_type_id = 1
GROUP BY 
		d.year,
		d.month

UNION

SELECT 
	YEAR(Date) Year,
	MONTH(Date) Month,
	COUNT(distinct FleetId) vehicle,
	SUM(Value) FuelCosts, 
	'fleet' source
FROM JAT_FM_ORB_AI.dbo.FM_FUEL_EXPENSES
GROUP BY
	YEAR(Date),
	MONTH(Date)

) RESULTS
ORDER BY RESULTS.Year, RESULTS.Month

