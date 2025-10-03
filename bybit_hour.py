import pandas as pd
import requests
import datetime
import logging
from pathlib import Path
import time
from typing import Optional
import sys
import argparse

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

class ByBitDataManager:
    def __init__(self, base_file: str = "bybit_hourly.csv", history_days: int = 183):  
        self.base_file = base_file
        self.base_url = "https://api.bybit.com/v5/market/kline"
        self.symbol = "BTCUSDT"
        self.interval = "60"  # <--- ИЗМЕНЕНО: 60 минут = 1 час
        self.history_days = history_days  # Сколько дней истории хранить
        
    def _parse_timestamp(self, timestamp: str) -> int:
        """Convert DDMMYYYY:HHMM format to Unix timestamp in milliseconds."""
        try:
            dt = datetime.datetime.strptime(timestamp, "%d%m%Y:%H%M")
            return int(dt.timestamp() * 1000)
        except ValueError as e:
            logger.error(f"Invalid timestamp format: {timestamp}. Expected format: DDMMYYYY:HHMM")
            raise

    def _format_timestamp(self, timestamp_ms: int) -> str:
        """Convert Unix timestamp in milliseconds to DDMMYYYY:HHMM format."""
        dt = datetime.datetime.fromtimestamp(timestamp_ms / 1000)
        return dt.strftime("%d%m%Y:%H%M")

    def _get_latest_timestamp(self) -> Optional[int]:
        """Get the latest timestamp from the base CSV file."""
        try:
            if Path(self.base_file).exists():
                df = pd.read_csv(self.base_file)
                if not df.empty:
                    return int(df['timestamp'].max())
            return None
        except Exception as e:
            logger.error(f"Error reading base file: {e}")
            return None

    def _probe_timestamp(self, timestamp: int) -> bool:
        """Probe if data exists at the given timestamp."""
        try:
            params = {
                "category": "linear",
                "symbol": self.symbol,
                "interval": self.interval,
                "start": timestamp,
                "end": timestamp + 3600000,  # <--- 1 час
                "limit": 1
            }
            
            response = requests.get(self.base_url, params=params)
            response.raise_for_status()
            data = response.json()
            
            if data['retCode'] != 0:
                raise Exception(f"API Error: {data['retMsg']}")
            
            return len(data['result']['list']) > 0
        except Exception as e:
            logger.error(f"Error probing timestamp: {e}")
            return False

    def _get_earliest_available_timestamp(self) -> int:
        """Find the earliest available timestamp for the symbol (now for last 6 months)."""
        try:
            six_months_ago = int((datetime.datetime.now() - datetime.timedelta(days=self.history_days)).timestamp() * 1000)
            
            if self._probe_timestamp(six_months_ago):
                logger.info("Found data 6 months ago, starting from there")
                return six_months_ago
            
            probe_date = six_months_ago
            while not self._probe_timestamp(probe_date):
                probe_date -= 3600000  # <--- Шаг назад на 1 час
                time.sleep(0.05)  # Чуть уменьшаем задержку, но не забываем про лимиты API
            
            logger.info(f"Earliest available date found: {self._format_timestamp(probe_date)}")
            return probe_date
        
        except Exception as e:
            logger.error(f"Error finding earliest timestamp: {e}")
            raise

    def _fetch_data(self, start_time: int, end_time: int) -> pd.DataFrame:
        """Fetch data from ByBit API."""
        try:
            params = {
                "category": "linear",
                "symbol": self.symbol,
                "interval": self.interval,
                "start": start_time,
                "end": end_time,
                "limit": 1000
            }
            
            response = requests.get(self.base_url, params=params)
            response.raise_for_status()
            data = response.json()
            
            if data['retCode'] != 0:
                raise Exception(f"API Error: {data['retMsg']}")
            
            klines = data['result']['list']
            df = pd.DataFrame(klines, columns=[
                'timestamp', 'open', 'high', 'low', 'close', 
                'volume', 'turnover'
            ])
            df['timestamp'] = df['timestamp'].astype(int)
            return df
        except requests.exceptions.RequestException as e:
            logger.error(f"API request failed: {e}")
            raise
        except Exception as e:
            logger.error(f"Error processing API response: {e}")
            raise

    def _trim_old_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Удаляем данные старше заданного периода (history_days)"""
        cutoff = int((datetime.datetime.now() - datetime.timedelta(days=self.history_days)).timestamp() * 1000)
        return df[df['timestamp'] >= cutoff]

    def fetch(self) -> None:
        """Fetch new data and update the base CSV file."""
        try:
            latest_timestamp = self._get_latest_timestamp()
            current_time = int(datetime.datetime.now().timestamp() * 1000)
            six_months_ago_ts = int((datetime.datetime.now() - datetime.timedelta(days=self.history_days)).timestamp() * 1000)
            
            if latest_timestamp is None:
                start_time = self._get_earliest_available_timestamp()
                logger.info("No existing data found. Starting from 6 months ago.")
            else:
                start_time = latest_timestamp + 3600000  # <--- Следующий час
            
            new_data = pd.DataFrame()
            while start_time < current_time:
                # API ByBit позволяет максимум 1000 свечей за запрос
                # Для часовых свечей: 1000 часов ≈ 41 день
                end_time = min(start_time + (1000 * 3600000), current_time)  
                logger.info(f"Fetching hourly data from {datetime.datetime.fromtimestamp(start_time/1000).strftime('%Y-%m-%d %H:%M')} "
                            f"to {datetime.datetime.fromtimestamp(end_time/1000).strftime('%Y-%m-%d %H:%M')}")
                
                df = self._fetch_data(start_time, end_time)
                if not df.empty:
                    logger.info(f"Added {len(df)} hourly candles")
                    new_data = pd.concat([new_data, df], ignore_index=True)
                start_time = end_time + 3600000  # <--- Смещаемся на следующий час
                time.sleep(0.1)
            
            if Path(self.base_file).exists():
                existing_data = pd.read_csv(self.base_file)
                existing_data['timestamp'] = existing_data['timestamp'].astype(int)
            else:
                existing_data = pd.DataFrame(columns=[
                    'timestamp', 'open', 'high', 'low', 'close', 'volume', 'turnover'
                ])
            
            combined_data = pd.concat([existing_data, new_data], ignore_index=True)
            combined_data = combined_data.drop_duplicates(subset=['timestamp'])
            combined_data = combined_data.sort_values('timestamp')
            combined_data = self._trim_old_data(combined_data)
            
            combined_data.to_csv(self.base_file, index=False)
            logger.info(f"Successfully updated {self.base_file} with {len(combined_data)} records "
                        f"(kept last {self.history_days} days)")
        
        except Exception as e:
            logger.error(f"Error in fetch operation: {e}")
            raise

    def get(self, start_time: str, end_time: str) -> str:
        """Get data for a specific time range and save to a new CSV file."""
        try:
            start_ts = self._parse_timestamp(start_time)
            end_ts = self._parse_timestamp(end_time)
            
            if not Path(self.base_file).exists():
                raise FileNotFoundError(f"Base file {self.base_file} not found. Please run fetch first.")
            
            df = pd.read_csv(self.base_file)
            df['timestamp'] = df['timestamp'].astype(int)
            
            mask = (df['timestamp'] >= start_ts) & (df['timestamp'] <= end_ts)
            filtered_df = df[mask]
            
            if filtered_df.empty:
                raise ValueError(f"No data found for the specified time range: {start_time} to {end_time}")
            
            output_file = f"dataset_hourly_{start_time}--{end_time}.csv"
            filtered_df.to_csv(output_file, index=False)
            logger.info(f"Successfully created {output_file} with {len(filtered_df)} records")
            
            return output_file
            
        except Exception as e:
            logger.error(f"Error in get operation: {e}")
            raise

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description='ByBit Hourly BTC/USDT Data Manager')
    subparsers = parser.add_subparsers(dest='command', help='Available commands')

    fetch_parser = subparsers.add_parser('fetch', help='Fetch new hourly data from ByBit')
    get_parser = subparsers.add_parser('get', help='Get hourly data for a specific time range')
    get_parser.add_argument('start_time', help='Start time in DDMMYYYY:HHMM format')
    get_parser.add_argument('end_time', help='End time in DDMMYYYY:HHMM format')

    args = parser.parse_args()

    manager = ByBitDataManager()

    if args.command == 'fetch':
        try:
            manager.fetch()
        except Exception as e:
            logger.error(f"Failed to fetch data: {e}")
            sys.exit(1)
    elif args.command == 'get':
        try:
            output_file = manager.get(args.start_time, args.end_time)
            print(f"Data saved to: {output_file}")
        except Exception as e:
            logger.error(f"Failed to get data: {e}")
            sys.exit(1)
    else:
        parser.print_help()
        sys.exit(1)
        