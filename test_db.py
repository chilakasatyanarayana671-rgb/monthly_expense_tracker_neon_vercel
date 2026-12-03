from database import get_connection

try:
    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT current_database() AS database,
                       current_timestamp AS server_time
            """)

            result = cursor.fetchone()

            print("Database connected successfully!")
            print("Database:", result["database"])
            print("Server Time:", result["server_time"])

except Exception as e:
    print("Database connection failed!")
    print("Error:", e)