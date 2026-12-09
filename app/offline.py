"""讓 transformers 只讀自己電腦上的檔案。要在 import transformers 之前 import 這個檔案。

transformers 預設會從網路下載並執行「加速程式」，這裡全部關掉：執行時不連網，也不跑沒看過的程式。
"""
import os

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["USE_HUB_KERNELS"] = "NO"
os.environ["TRANSFORMERS_VERBOSITY"] = "error"  # 不顯示「沒有加速程式」的提醒
