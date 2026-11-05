import React, { useState, useEffect } from "react";
import axios from "axios";
import { Calendar, TrendingUp, Clock, AlertCircle, Filter, RefreshCw } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

const News = () => {
  const [events, setEvents] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [filter, setFilter] = useState({
    impact: "all",
    currency: "all",
    timeframe: "all"
  });

  useEffect(() => {
    fetchEvents();
  }, []);

  const fetchEvents = async () => {
    setLoading(true);
    try {
      const response = await axios.get(`${API}/economic-calendar/events`);
      if (response.data.success) {
        setEvents(response.data.events || []);
      }
    } catch (error) {
      console.error("Error fetching economic events:", error);
      toast.error("Failed to load economic calendar");
    } finally {
      setLoading(false);
    }
  };

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const res = await axios.post(`${API}/economic-calendar/refresh`);
      await fetchEvents();
      if (res.data.refreshed === false) {
        toast.warning("ForexFactory did not answer: showing the previous events");
      } else {
        toast.success("Calendar refreshed!");
      }
    } catch {
      toast.error("Failed to refresh the calendar");
    } finally {
      setRefreshing(false);
    }
  };

  // Get unique currencies
  const currencies = [...new Set(events.map(e => e.currency).filter(Boolean))].sort();

  // Filter events
  const filteredEvents = events.filter(event => {
    if (filter.impact !== "all" && event.impact !== filter.impact) return false;
    if (filter.currency !== "all" && event.currency !== filter.currency) return false;
    
    if (filter.timeframe === "today") {
      const now = new Date();
      const eventDate = new Date(event.date);
      return eventDate.toDateString() === now.toDateString();
    } else if (filter.timeframe === "upcoming") {
      const now = new Date();
      const eventDate = new Date(event.date);
      return eventDate > now;
    }
    
    return true;
  });

  // Group events by date
  const groupedEvents = filteredEvents.reduce((acc, event) => {
    const date = new Date(event.date).toLocaleDateString('en-US', { 
      weekday: 'long', 
      year: 'numeric', 
      month: 'long', 
      day: 'numeric' 
    });
    if (!acc[date]) acc[date] = [];
    acc[date].push(event);
    return acc;
  }, {});

  const getImpactColor = (impact) => {
    switch (impact?.toLowerCase()) {
      case 'high':
        return 'bg-red-500/20 text-red-400 border-red-500/30';
      case 'medium':
        return 'bg-amber-500/20 text-amber-400 border-amber-500/30';
      case 'low':
        return 'bg-gray-500/20 text-gray-400 border-gray-500/30';
      default:
        return 'bg-blue-500/20 text-blue-400 border-blue-500/30';
    }
  };

  const getImpactIcon = (impact) => {
    switch (impact?.toLowerCase()) {
      case 'high':
        return '🔴';
      case 'medium':
        return '🟡';
      case 'low':
        return '🟢';
      default:
        return '⚪️';
    }
  };

  return (
    <div className="h-screen flex flex-col overflow-hidden">
      {/* Header */}
      <div className="p-6 border-b border-white/10 bg-[#0f1629]">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-3xl font-bold text-white flex items-center gap-3">
              <Calendar className="w-8 h-8 text-emerald-400" />
              Economic Calendar
            </h1>
            <p className="text-gray-400 text-sm mt-1">
              ForexFactory news events - Track high-impact economic releases
            </p>
          </div>
          <Button 
            onClick={handleRefresh}
            disabled={refreshing}
            variant="outline"
            className="bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-400 border-emerald-500/30"
          >
            <RefreshCw className={`w-4 h-4 mr-2 ${refreshing ? 'animate-spin' : ''}`} />
            Refresh
          </Button>
        </div>
      </div>

      {/* Filters */}
      <div className="p-6 border-b border-white/10 bg-[#0a0e27]">
        <div className="flex items-center gap-2 mb-3">
          <Filter className="w-4 h-4 text-emerald-400" />
          <h3 className="text-white font-semibold">Filters</h3>
        </div>
        
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          <div>
            <label className="text-gray-400 text-xs mb-2 block">Impact Level</label>
            <Select value={filter.impact} onValueChange={(value) => setFilter({ ...filter, impact: value })}>
              <SelectTrigger className="bg-white/5 border-white/10 text-white">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                <SelectItem value="all">All Impacts</SelectItem>
                <SelectItem value="High">🔴 High Impact</SelectItem>
                <SelectItem value="Medium">🟡 Medium Impact</SelectItem>
                <SelectItem value="Low">🟢 Low Impact</SelectItem>
              </SelectContent>
            </Select>
          </div>

          <div>
            <label className="text-gray-400 text-xs mb-2 block">Currency</label>
            <Select value={filter.currency} onValueChange={(value) => setFilter({ ...filter, currency: value })}>
              <SelectTrigger className="bg-white/5 border-white/10 text-white">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                <SelectItem value="all">All Currencies</SelectItem>
                {currencies.map(curr => (
                  <SelectItem key={curr} value={curr}>{curr}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div>
            <label className="text-gray-400 text-xs mb-2 block">Timeframe</label>
            <Select value={filter.timeframe} onValueChange={(value) => setFilter({ ...filter, timeframe: value })}>
              <SelectTrigger className="bg-white/5 border-white/10 text-white">
                <SelectValue />
              </SelectTrigger>
              <SelectContent className="bg-[#1a2236] border-white/10 text-white">
                <SelectItem value="all">All Events</SelectItem>
                <SelectItem value="today">Today Only</SelectItem>
                <SelectItem value="upcoming">Upcoming Only</SelectItem>
              </SelectContent>
            </Select>
          </div>
        </div>
      </div>

      {/* Events List */}
      <div className="flex-1 overflow-y-auto p-6 space-y-6">
        {loading ? (
          <div className="space-y-4">
            {Array.from({ length: 5 }).map((_, i) => (
              <Card key={i} className="bg-white/5 border-white/10">
                <CardContent className="p-4">
                  <Skeleton className="h-6 w-3/4 bg-white/10 mb-2" />
                  <Skeleton className="h-4 w-1/2 bg-white/10" />
                </CardContent>
              </Card>
            ))}
          </div>
        ) : filteredEvents.length === 0 ? (
          <Card className="bg-white/5 border-white/10">
            <CardContent className="p-8 text-center">
              <AlertCircle className="w-12 h-12 text-gray-500 mx-auto mb-4" />
              <p className="text-gray-400">No events found with current filters</p>
            </CardContent>
          </Card>
        ) : (
          Object.entries(groupedEvents).map(([date, dayEvents]) => (
            <div key={date} className="space-y-4">
              <h2 className="text-xl font-bold text-white flex items-center gap-2 sticky top-0 bg-[#0a0e27] py-2 z-10">
                <Calendar className="w-5 h-5 text-emerald-400" />
                {date}
                <Badge className="bg-emerald-500/20 text-emerald-400 border-emerald-500/30 ml-2">
                  {dayEvents.length} events
                </Badge>
              </h2>

              <div className="space-y-3">
                {dayEvents.map((event, idx) => (
                  <Card key={idx} className="bg-white/5 border-white/10 hover:bg-white/10 transition-colors">
                    <CardContent className="p-4">
                      <div className="flex items-start justify-between gap-4">
                        <div className="flex-1">
                          <div className="flex items-center gap-3 mb-2">
                            <Badge className={getImpactColor(event.impact)}>
                              {getImpactIcon(event.impact)} {event.impact || 'Unknown'}
                            </Badge>
                            
                            <Badge variant="outline" className="text-white border-white/20">
                              {event.currency}
                            </Badge>
                            
                            <div className="flex items-center gap-1 text-gray-400 text-sm">
                              <Clock className="w-3 h-3" />
                              {new Date(event.date).toLocaleTimeString('en-US', { 
                                hour: '2-digit', 
                                minute: '2-digit',
                                hour12: false 
                              })}
                            </div>
                          </div>

                          <h3 className="text-white font-semibold text-lg mb-2">
                            {event.title}
                          </h3>

                          {(event.previous || event.forecast || event.actual) && (
                            <div className="flex items-center gap-4 text-sm">
                              {event.previous && (
                                <div className="flex items-center gap-1">
                                  <span className="text-gray-400">Previous:</span>
                                  <span className="text-white font-mono">{event.previous}</span>
                                </div>
                              )}
                              {event.forecast && (
                                <div className="flex items-center gap-1">
                                  <span className="text-gray-400">Forecast:</span>
                                  <span className="text-amber-400 font-mono">{event.forecast}</span>
                                </div>
                              )}
                              {event.actual && (
                                <div className="flex items-center gap-1">
                                  <span className="text-gray-400">Actual:</span>
                                  <span className="text-emerald-400 font-mono font-bold">{event.actual}</span>
                                </div>
                              )}
                            </div>
                          )}
                        </div>

                        {event.impact === 'High' && (
                          <div className="flex-shrink-0">
                            <div className="p-2 bg-red-500/20 rounded-lg border border-red-500/30">
                              <TrendingUp className="w-5 h-5 text-red-400" />
                            </div>
                          </div>
                        )}
                      </div>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
};

export default News;
