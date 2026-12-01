"""Daily revenue: one row per day with the summed cents and the order count."""
import argparse

from pyspark.sql import SparkSession
from pyspark.sql import functions as F


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--in", dest="src", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    spark = (
        SparkSession.builder.master("local[1]")
        .appName("daily_revenue")
        .config("spark.sql.shuffle.partitions", "1")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    orders = spark.read.csv(args.src, header=True, schema="day string, sku string, amount_cents long")
    daily = orders.groupBy("day").agg(F.sum("amount_cents").alias("revenue_cents"), F.count("*").alias("orders"))
    daily.coalesce(1).write.mode("overwrite").option("header", True).csv(args.out)
    spark.stop()


if __name__ == "__main__":
    main()
