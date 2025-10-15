#!/bin/bash

echo "🚗 Starting ANPR System..."
echo "=========================="

# Check if Docker is installed
if ! command -v docker &> /dev/null; then
    echo "❌ Docker is not installed. Please install Docker first."
    exit 1
fi

# Check if Docker Compose is installed
if ! command -v docker-compose &> /dev/null && ! docker compose version &> /dev/null; then
    echo "❌ Docker Compose is not installed. Please install Docker Compose first."
    exit 1
fi

# Build and start the containers
echo "🔨 Building and starting containers..."
docker compose up --build -d

# Wait for services to be ready
echo "⏳ Waiting for services to start..."
sleep 10

# Check if service is running
if curl -f http://localhost:8000/ &> /dev/null; then
    echo "✅ ANPR System is running successfully!"
    echo ""
    echo "🌐 Access the web interface at: http://localhost:8000"
    echo "📚 API documentation at: http://localhost:8000/docs"
    echo ""
    echo "🛑 To stop the system, run: docker compose down"
else
    echo "❌ Failed to start the system. Check the logs:"
    echo "   docker compose logs"
fi
