package com.workbuddy.stockmon;

/** 一根 K 线：日期 + OHLCV。数值可为 null（缺项），日期为 YYYY-MM-DD。 */
public class Bar {
    public String date;
    public Double open, close, high, low, volume;

    public Bar(String date, Double open, Double close, Double high, Double low, Double volume) {
        this.date = date;
        this.open = open;
        this.close = close;
        this.high = high;
        this.low = low;
        this.volume = volume;
    }
}
