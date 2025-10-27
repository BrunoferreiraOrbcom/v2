--- INSPECT forecast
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
	WHERE ct.cost_type_code='INSPECT'
	GROUP BY 
			d.year,
			d.month

	UNION

	SELECT 
			d.year,
			d.month,
			vehicle_id vehicle_id,
			SUM(amount)
	FROM fact_cost_line_daily f
	INNER JOIN dim_date d on d.date_id = f.date_id
	INNER JOIN dim_cost_type ct on ct.cost_type_id = f.cost_type_id
	WHERE ct.cost_type_code='INSPECT'
	GROUP BY 
			d.year,
			vehicle_id,
			d.month
) RESULTS
ORDER BY RESULTS.Year, RESULTS.Month
