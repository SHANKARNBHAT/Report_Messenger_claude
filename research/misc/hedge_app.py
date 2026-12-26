import sys; sys.path.insert(0, r"C:\Users\shank\Report_Messenger_claude")
import pandas as pd, index_selling_page as p
sells = pd.DataFrame([{"id":"a-S","net":7212.7,"margin":176829.0,"System":"SELL ATM HA"}])
hedged = pd.DataFrame([{"id":"a-S-H","System":"HEDGED ATM HA","net":3857.7,"margin":8793.0,"entry_time":1797924780000,
    "exit_time":1797935700000,"symbol":"BANKNIFTY 29DEC 61900 PE / 61400","qty":30,"sold_entry":406.9,"wing_entry":200.0,
    "entry":206.9,"sold_exit":164.05,"wing_exit":90.0,"exit":74.05,"reason":"3:15 PM square-off"}])
p.show_hedged(hedged, sells)
